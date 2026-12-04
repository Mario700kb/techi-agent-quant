"""Strategy Factory SF-1: the version registry (bundled specification files -> immutable rows).

A version is registered from a file in ``config/strategies`` (shipped with the build), never
from free text: SF-1 accepts no specification over the API. Registering the same content twice
returns the existing row; the same strategy id and version label with different content is
refused (a change needs a new version label).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryStrategyVersion
from maq_api.factory.spec import StrategySpec, load

STRATEGY_DIR = "strategies"
FILE_NAME = re.compile(r"^SF-[A-Z0-9-]+\.v\d+\.\d+(\.\d+)?\.ya?ml$")


class RegistryError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# Rollback compatibility (2026-11-24): a version registered by a newer build may use format fields
# this build does not know. It is listed from its database columns and marked unreadable (never a
# crash of the whole page); its detail and status refuse with this message.
UNREADABLE = "newer specification format: this build cannot read this version (use a newer build)"


def readable(row: FactoryStrategyVersion) -> StrategySpec | None:
    try:
        return load(row.spec)
    except ValidationError:
        return None


def _unreadable(row: FactoryStrategyVersion) -> dict[str, Any]:
    return {"version_id": row.id, "strategy_id": row.strategy_id, "version": row.version_label,
            "status": row.status, "engine": row.engine, "instrument": row.instrument,
            "timeframe": row.timeframe, "type": "unreadable", "backtest_ready": False,
            "blockers": [UNREADABLE], "open_conventions": 0, "evidence_needed": None,
            "evidence_needed_by_server": {}, "evidence": [], "satisfied": {},
            "timezone": {"status": "UNREADABLE"}, "server": None, "by_server": {},
            "ready_servers": [], "readable": False}  # fmt: skip


def bundled_files(config_dir: Path) -> list[Path]:
    folder = config_dir / STRATEGY_DIR
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and FILE_NAME.match(p.name))


def read_file(config_dir: Path, name: str) -> StrategySpec:
    if not FILE_NAME.match(name):
        raise RegistryError("bad_name", "not a strategy file name")
    path = config_dir / STRATEGY_DIR / name
    if not path.is_file():
        raise RegistryError("not_found", f"no bundled strategy file {name}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return load(data if isinstance(data, dict) else {})
    except (yaml.YAMLError, ValidationError) as error:
        raise RegistryError("invalid", f"{name}: {str(error)[:600]}") from None


def summary(spec: StrategySpec) -> dict[str, Any]:
    blockers = spec.blockers()
    return {
        "version_id": spec.version_id(), "strategy_id": spec.strategy_id, "version": spec.version,
        "status": spec.status, "engine": spec.engine, "instrument": spec.instrument,
        "timeframe": spec.timeframe, "type": spec.type, "backtest_ready": not blockers,
        "blockers": blockers,
        "open_conventions": sum(1 for c in spec.conventions if c.status == "unresolved"),
        "evidence_needed": sum(len(c.requires or []) for c in spec.conventions),
    }  # fmt: skip


def view(session: Session, config_dir: Path) -> dict[str, Any]:
    """Registered versions and bundled files (with whether each is registered)."""
    rows = list(session.scalars(select(FactoryStrategyVersion)
                                .order_by(FactoryStrategyVersion.registered_at.desc())))  # fmt: skip
    registered = {r.id for r in rows}
    versions = []
    for r in rows:
        spec = readable(r)
        known = (
            {**summary(spec), **_evidence(session, r.id)} if spec is not None else _unreadable(r)
        )
        versions.append({**known, "registered_at": r.registered_at.isoformat(),
                         "registered_by": r.registered_by, "source_file": r.source_file})  # fmt: skip
    bundled: list[dict[str, Any]] = []
    for path in bundled_files(config_dir):
        try:
            spec = read_file(config_dir, path.name)
        except RegistryError as error:
            bundled.append({"file": path.name, "valid": False, "error": str(error)})
            continue
        bundled.append({"file": path.name, "valid": True, "registered": spec.version_id() in registered,
                        **summary(spec)})  # fmt: skip
    return {"versions": versions, "bundled": bundled}


def detail(session: Session, version_id: str) -> dict[str, Any] | None:
    row = session.get(FactoryStrategyVersion, version_id)
    if row is None:
        return None
    spec = readable(row)
    if spec is None:
        raise RegistryError("unreadable", UNREADABLE)
    return {**summary(spec), **_evidence(session, row.id), "spec": spec.model_dump(mode="json"),
            "registered_at": row.registered_at.isoformat(), "registered_by": row.registered_by,
            "source_file": row.source_file}  # fmt: skip


def _evidence(session: Session, version_id: str) -> dict[str, Any]:
    """For a registered version, the blockers left after the recorded evidence (SF-2)."""
    from maq_api.factory import evidence

    st = evidence.status(session, version_id)
    # IC-2a audit: evidence is counted per broker server; with several servers there is no single
    # count (``evidence_needed`` is None, never 0) and each server has its own
    per_server = {
        srv: sum(1 for b in v["open"] if "needs evidence" in b)
        for srv, v in st["by_server"].items()
    }
    needed = sum(1 for b in st["open"] if "needs evidence" in b) if len(per_server) <= 1 else None
    return {"blockers": st["open"], "backtest_ready": st["backtest_ready"],
            "evidence_needed": needed, "evidence_needed_by_server": per_server,
            "evidence": st["evidence"], "satisfied": st["satisfied"], "timezone": st["timezone"],
            "server": st["server"], "by_server": st["by_server"], "ready_servers": st["ready_servers"]}  # fmt: skip


def register(session: Session, config_dir: Path, name: str,
             operator: str | None) -> tuple[FactoryStrategyVersion, bool]:  # fmt: skip
    """Register a bundled file; returns (row, created)."""
    return _register(session, read_file(config_dir, name), name, operator)


def register_spec(session: Session, data: dict[str, Any], source: str,
                  operator: str | None) -> tuple[FactoryStrategyVersion, bool]:  # fmt: skip
    """Register a strategy given as DATA (a campaign's generated or improved version): the same grammar validation,
    immutable version id and label rules as a bundled file. ``source`` names its origin (never a path)."""
    try:
        spec = load(dict(data))
    except ValidationError as error:
        raise RegistryError("invalid", f"{source}: {str(error)[:600]}") from None
    return _register(session, spec, source[:120], operator)


def _register(session: Session, spec: StrategySpec, name: str,
              operator: str | None) -> tuple[FactoryStrategyVersion, bool]:  # fmt: skip
    version_id = spec.version_id()
    existing = session.get(FactoryStrategyVersion, version_id)
    if existing is not None:
        return existing, False
    clash = session.scalars(select(FactoryStrategyVersion).where(
        FactoryStrategyVersion.strategy_id == spec.strategy_id,
        FactoryStrategyVersion.version_label == spec.version)).first()  # fmt: skip
    if clash is not None:
        raise RegistryError("version_label_taken",
                            f"{spec.strategy_id} {spec.version} is already registered with "
                            "different content: give the changed file a new version")  # fmt: skip
    row = FactoryStrategyVersion(
        id=version_id, strategy_id=spec.strategy_id, version_label=spec.version,
        status=spec.status, engine=spec.engine, instrument=spec.instrument,
        timeframe=spec.timeframe, spec=spec.model_dump(mode="json"), source_file=name,
        registered_by=operator,
    )  # fmt: skip
    session.add(row)
    session.flush()
    return row, True

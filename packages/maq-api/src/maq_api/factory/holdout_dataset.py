"""The protected hold-out dataset: a SEALED descriptor and the only loader of its bars (v03.5.1).

The protected hold-out (market data from ``holdout.HOLDOUT_START``, 2026-08-11T01:30Z) is never read in
development and never read by research. This module is its integration interface:

* ``Descriptor`` (``techi-holdout-dataset/1``, closed): the sha256 and size of the sealed file, the broker
  server, the instrument/timeframe, the window, the declared bar count and the provenance; its id is the
  sha256 of its canonical JSON. A real (non-synthetic) descriptor must lie inside the protected window.
* ``register`` / ``verify``: record or check a descriptor WITHOUT reading a bar (``verify`` may ``stat``
  the file for its size; it never opens it). Registration is append-only and audited.
* ``load``: the ONLY function that opens a sealed file. It refuses unless the version's one-time claim
  (``strategy_holdout_evaluations`` ``claimed``) is COMMITTED (read in a new session), names this dataset,
  matches its synthetic flag, no completed evaluation exists, and ``MAQ_HOLDOUT_EVALUATION_AUTHORIZED``
  names the version. Then the bytes must match the descriptor (sha256, size) before anything is parsed,
  and every bar must lie in the declared window (count = declared rows).
* ``SealedHoldoutSource``: the ``holdout.HoldoutSource`` over ``load`` (bars are read lazily, after the
  claim). Tests use SYNTHETIC sealed fixtures only (``synthetic: true``, provenance ``synthetic...``).
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api import messages
from maq_api.db.models import StrategyHoldoutDataset, StrategyHoldoutEvaluation
from maq_api.factory import holdout

FORMAT: Final = "techi-holdout-dataset/1"
FILE_FORMAT: Final = "techi-mt5-export/1"
AUDIT_ACTION: Final = "factory.holdout_dataset_registered"
AUDIT_TARGET: Final = "holdout_dataset"
SERVER_RE: Final = r"^[A-Za-z0-9 ._()\-]{1,128}$"
HEX64: Final = r"^[0-9a-f]{64}$"


class HoldoutDatasetError(holdout.HoldoutError):
    pass


def _refuse(code: str, status: int = 409, **params: messages.Param) -> HoldoutDatasetError:
    return HoldoutDatasetError(
        code.removeprefix("promotion."), messages.ref(code, **params), status
    )


# --------------------------------------------------------------------------- the descriptor
class Window(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    start: datetime
    end: datetime


class SealedData(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    sha256: str = Field(pattern=HEX64)
    bytes: int = Field(gt=0)
    rows: int = Field(gt=0)
    file_format: Literal["techi-mt5-export/1"] = FILE_FORMAT


class Provenance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source: str = Field(min_length=3, max_length=200)
    exported_by: str = Field(min_length=1, max_length=100)
    exported_at: datetime
    sealed_by: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=500)


class Descriptor(BaseModel):
    """The sealed hold-out dataset; nothing in it is market data."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    format: Literal["techi-holdout-dataset/1"]
    instrument: str = Field(pattern=r"^[A-Z0-9._]{3,16}$")
    timeframe: Literal["M5"]
    server: str = Field(pattern=SERVER_RE)
    window: Window
    data: SealedData
    provenance: Provenance
    synthetic: bool

    def canonical(self) -> bytes:
        body = self.model_dump(mode="json")
        return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()

    def dataset_id(self) -> str:
        return hashlib.sha256(self.canonical()).hexdigest()


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def problems(desc: Descriptor, now: datetime | None = None) -> list[str]:
    """Every structural reason the descriptor cannot be a sealed hold-out (empty: it can). Reads no file."""
    now = now or datetime.now(UTC)
    start, end = _utc(desc.window.start), _utc(desc.window.end)
    out = []
    if not start < end:
        out.append("the window must end after it starts")
    synthetic_source = desc.provenance.source.lower().startswith("synthetic")
    if desc.synthetic and not synthetic_source:
        out.append("a synthetic descriptor's provenance source starts with 'synthetic'")
    if not desc.synthetic:
        if synthetic_source or "synthetic" in desc.provenance.source.lower():
            out.append("a real descriptor cannot name a synthetic source")
        if start < holdout.HOLDOUT_START:
            out.append(
                f"a real hold-out window starts at or after {holdout.HOLDOUT_START.isoformat()}"
            )
        if end > now:
            out.append("the window ends in the future")
    return out


def parse(raw: Mapping[str, Any] | bytes) -> Descriptor:
    try:
        data = json.loads(raw) if isinstance(raw, bytes) else dict(raw)
        desc = Descriptor.model_validate(data)
    except (ValidationError, ValueError) as error:
        detail = error.errors()[0]["msg"] if isinstance(error, ValidationError) else "not JSON"
        raise _refuse("promotion.holdout_dataset_invalid", 422, detail=str(detail)[:200]) from None
    found = problems(desc)
    if found:
        raise _refuse("promotion.holdout_dataset_invalid", 422, detail="; ".join(found))
    return desc


def verify(desc: Descriptor, path: str | None = None) -> dict[str, Any]:
    """The descriptor's checks and, with ``path``, the sealed file's presence and size (``os.stat`` only:
    the file is never opened here)."""
    found = problems(desc)
    file: dict[str, Any] | None = None
    if path is not None:
        try:
            size = os.stat(path).st_size
        except OSError:
            found.append("the sealed file is not there")
        else:
            file = {"bytes": size, "matches_declared_size": size == desc.data.bytes}
            if size != desc.data.bytes:
                found.append(
                    f"the sealed file has {size} bytes, the descriptor declares {desc.data.bytes}"
                )
    return {"dataset_id": desc.dataset_id(), "format": desc.format, "synthetic": desc.synthetic,
            "server": desc.server, "instrument": desc.instrument, "timeframe": desc.timeframe,
            "window": {"start": _utc(desc.window.start).isoformat(), "end": _utc(desc.window.end).isoformat()},
            "data_sha256": desc.data.sha256, "rows": desc.data.rows, "ok": not found, "problems": found,
            "file": file, "bars_read": 0}  # fmt: skip


def find(session: Session, dataset_id: str) -> StrategyHoldoutDataset | None:
    return session.get(StrategyHoldoutDataset, dataset_id)


def register(session: Session, desc: Descriptor, *, actor: str | None, ip: str | None = None,
             allow_synthetic: bool = False) -> StrategyHoldoutDataset:  # fmt: skip
    """Record the descriptor (append-only, audited). Never reads the sealed file."""
    from maq_api.security import audit

    if desc.synthetic and not allow_synthetic:
        raise _refuse("promotion.holdout_dataset_synthetic")
    found = problems(desc)
    if found:
        raise _refuse("promotion.holdout_dataset_invalid", 422, detail="; ".join(found))
    dataset_id = desc.dataset_id()
    if find(session, dataset_id) is not None or session.scalars(select(StrategyHoldoutDataset).where(
            StrategyHoldoutDataset.data_sha256 == desc.data.sha256)).first() is not None:  # fmt: skip
        raise _refuse("promotion.holdout_dataset_known", dataset=dataset_id[:12])
    body = json.loads(desc.canonical())
    audit_row = audit.append(
        session, action=AUDIT_ACTION, target_type=AUDIT_TARGET, target_id=dataset_id,
        summary=f"sealed hold-out dataset {desc.instrument} {desc.timeframe} {desc.server} registered"
                + (" (SYNTHETIC)" if desc.synthetic else ""),
        details={"descriptor": body, "bars_read": 0}, actor=actor, ip=ip,
    )  # fmt: skip
    row = StrategyHoldoutDataset(
        id=dataset_id, format=desc.format, instrument=desc.instrument, timeframe=desc.timeframe,
        server=desc.server, window_start=_utc(desc.window.start), window_end=_utc(desc.window.end),
        data_sha256=desc.data.sha256, data_bytes=desc.data.bytes, rows=desc.data.rows,
        synthetic=desc.synthetic, descriptor=body, registered_by=actor, audit_event_id=audit_row.id,
    )  # fmt: skip
    session.add(row)
    session.flush()
    return row


def view(row: StrategyHoldoutDataset) -> dict[str, Any]:
    return {"dataset_id": row.id, "instrument": row.instrument, "timeframe": row.timeframe, "server": row.server,
            "window": {"start": _utc(row.window_start).isoformat(), "end": _utc(row.window_end).isoformat()},
            "data_sha256": row.data_sha256, "bytes": row.data_bytes, "rows": row.rows, "synthetic": row.synthetic,
            "provenance": (row.descriptor or {}).get("provenance"), "registered_by": row.registered_by,
            "audit_event_id": row.audit_event_id, "registered_at": _utc(row.created_at).isoformat()}  # fmt: skip


def listing(session: Session) -> list[dict[str, Any]]:
    return [
        view(r)
        for r in session.scalars(
            select(StrategyHoldoutDataset).order_by(StrategyHoldoutDataset.created_at)
        )
    ]


def passing_trial_server(session: Session, trial_row: int | None) -> str | None:
    """The broker server of the version's passing trial (its dataset's export header, else its settings)."""
    from maq_api.db.models import FactoryTrial
    from maq_api.factory import evidence

    trial = session.get(FactoryTrial, trial_row) if trial_row is not None else None
    if trial is None:
        return None
    return evidence.trial_server(session, trial) or (trial.result or {}).get("server")


def check_fit(
    session: Session, st: Any, dataset_id: str, *, synthetic: bool
) -> StrategyHoldoutDataset:
    """The sealed dataset fits the version (``st``: its ``lifecycle.VersionState``): the same instrument, an M5
    version (M15/H1 hold-outs are not supported yet), the server of the passing trial (never another broker's
    data, IC-2a) and the source's synthetic flag. Reads no bar."""
    from maq_api.db.models import FactoryStrategyVersion

    row = find(session, dataset_id)
    if row is None:
        raise _refuse("promotion.holdout_dataset_unknown", 404, dataset=dataset_id[:12])
    version = session.get(FactoryStrategyVersion, st.version_id)
    assert version is not None
    server = passing_trial_server(session, st.derived.passing_trial)
    found = []
    if row.synthetic != synthetic:
        found.append("the source's synthetic flag differs from the descriptor's")
    if row.instrument != version.instrument:
        found.append(f"the dataset is {row.instrument}, the version {version.instrument}")
    if version.timeframe != row.timeframe:
        found.append(f"the version is {version.timeframe}; only M5 hold-outs are supported")
    if server != row.server:
        found.append(
            f"the dataset is of server {row.server}, the passing trial of {server or 'an unknown server'}"
        )
    if found:
        raise _refuse("promotion.holdout_dataset_mismatch", detail="; ".join(found))
    return row


# --------------------------------------------------------------------------- the loader (the only read)
def _read_sealed(path: str) -> bytes:
    """Open the sealed file (called ONLY by ``load``, after every guard)."""
    with open(path, "rb") as handle:
        return handle.read()


Reader = Callable[[str], bytes]


def load_guard(database: Any, dataset_id: str, version_id: str, *,
               environ: Mapping[str, str]) -> StrategyHoldoutDataset:  # fmt: skip
    """Every precondition of reading the sealed file, in a NEW session (only committed rows count)."""
    if environ.get(holdout.AUTH_ENV, "") != version_id:
        raise holdout._refuse("lifecycle.holdout_not_authorized", env=holdout.AUTH_ENV)
    with database.session() as session:
        row = find(session, dataset_id)
        if row is None:
            raise _refuse("promotion.holdout_dataset_unknown", 404, dataset=dataset_id[:12])
        rows = list(session.scalars(select(StrategyHoldoutEvaluation).where(
            StrategyHoldoutEvaluation.strategy_version_id == version_id)))  # fmt: skip
        claim = next((r for r in rows if r.kind == "claimed"), None)
        if claim is None:
            raise _refuse("promotion.holdout_load_needs_claim")
        if any(r.kind == "completed" for r in rows):
            raise _refuse("promotion.holdout_load_completed")
        if (claim.details or {}).get("dataset") != dataset_id or claim.synthetic != row.synthetic:
            raise _refuse("promotion.holdout_load_other_dataset")
        session.expunge(row)
        session.rollback()  # read only
    return row


def load(database: Any, dataset_id: str, version_id: str, path: str, *, rule: str,
         environ: Mapping[str, str], reader: Reader | None = None) -> tuple[list[Any], Any]:  # fmt: skip
    """(UTC bars, contract) of the sealed dataset, only for the version holding its committed claim."""
    from maq_api.factory import backtest, mt5_export

    row = load_guard(database, dataset_id, version_id, environ=environ)
    data = (reader or _read_sealed)(path)
    sha = hashlib.sha256(data).hexdigest()
    if sha != row.data_sha256 or len(data) != row.data_bytes:
        raise _refuse(
            "promotion.holdout_load_file", detail="sha256 or size differs (nothing parsed)"
        )
    try:
        export = mt5_export.parse(data)
    except mt5_export.ExportError as error:
        raise _refuse("promotion.holdout_load_file", detail=str(error)[:200]) from None
    meta = export.meta
    if (meta.get("server") or "") != row.server or (meta.get("symbol") or "") != row.instrument:
        raise _refuse(
            "promotion.holdout_load_file", detail="the export header is of another server or symbol"
        )
    bars = backtest.load_bars(export, rule)
    start, end = _utc(row.window_start), _utc(row.window_end)
    if len(bars) != row.rows or any(not start <= b.time <= end for b in bars):
        raise _refuse(
            "promotion.holdout_load_file",
            detail="the bars are not the declared rows inside the window",
        )
    return bars, backtest.contract_from(export)


class SealedHoldoutSource:
    """A ``holdout.HoldoutSource`` over a registered sealed dataset; ``bars()`` goes through ``load``."""

    def __init__(self, database: Any, dataset_id: str, version_id: str, path: str, *, rule: str,
                 environ: Mapping[str, str], reader: Reader | None = None) -> None:  # fmt: skip
        with database.session() as session:
            row = find(session, dataset_id)
            if row is None:
                raise _refuse("promotion.holdout_dataset_unknown", 404, dataset=dataset_id[:12])
            self.synthetic: bool = bool(row.synthetic)
            session.rollback()
        self.database, self.dataset_id, self.version_id, self.path = (
            database,
            dataset_id,
            version_id,
            path,
        )
        self.rule, self.environ, self.reader = rule, environ, reader
        self.description = f"sealed {FORMAT} {dataset_id[:12]}" + (
            " (synthetic)" if self.synthetic else ""
        )
        self.contract: Any = None
        self.reads = 0

    def bars(self) -> Sequence[Any]:
        bars, self.contract = load(self.database, self.dataset_id, self.version_id, self.path, rule=self.rule,
                                   environ=self.environ, reader=self.reader)  # fmt: skip
        self.reads += 1
        return bars

"""G14: warm-up and exposure controls of the proposed validation windows V1 / V2 (local; read only).

(a) ``read_range_problem``: a NEW development, robustness or native-parity read range (warm-up included) that touches
V (reserved or eligible) or the embargo ``[2021-12-31T00:00Z, 2022-01-03T00:00Z)`` is refused; a range whose own
window is clear but whose WARM-UP reaches into V or the embargo gets the code ``warmup_in_validation_span``. Recorded
packages and reports are never rewritten.

(b) ``scan`` (``techi-validation-exposure/1``): every recorded read of market data that overlaps V1 or V2, by kind:

* ``generation``: a factory campaign's dataset (its pre-registered research context reached the AI generator);
* ``optimization``: an SF2 screening ``search`` job or a campaign job with role ``optimization``;
* ``selection``: an SF2 screening ``selection`` job (a selection look);
* ``learning``: an accepted research evidence record that is learning-eligible;
* ``development_backtest``: a research job (read range = its first warm-up bar .. window end when recorded, else the
  registered dataset's first bar .. window end, else the window), an accepted evidence record, a factory dataset used
  by trials;
* ``robustness``: a research job linked to a campaign with role ``robustness``;
* ``native_warmup``: the first bars of a native export or tester run before its window (indicator warm-up), and the
  documented constant ``NATIVE_IS_WARMUP`` (A6 section 11, G14);
* ``integrity_read``: a registered dataset whose bars were read for admission (quality, coverage) only.

Rule (``EXPOSURE_RULE``): any generation / optimization / learning / selection / development_backtest / robustness
overlap makes the window NOT eligible; native_warmup and integrity_read overlaps are recorded and need an explicit
operator acknowledgement (by record id) in the eligibility decision: never silently ignored. Server-time ranges are
widened by 3 h on each side (the program's convention, ``services.research_datasets.exposure``).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from maq_api.research import spans
from maq_api.research.validation_protocol import EMBARGO, WINDOWS

FORMAT: Final = "techi-validation-exposure/1"
KINDS: Final = ("generation", "optimization", "learning", "selection", "development_backtest", "robustness",
                "native_warmup", "integrity_read")  # fmt: skip
BLOCKING: Final = (
    "generation",
    "optimization",
    "learning",
    "selection",
    "development_backtest",
    "robustness",
)
ACKNOWLEDGE: Final = ("native_warmup", "integrity_read")
EXPOSURE_RULE: Final = {
    "id": "techi-validation-exposure-rule/1",
    "not_eligible": list(BLOCKING),
    "operator_acknowledgement_required": list(ACKNOWLEDGE),
    "never_ignored": True,
}
SERVER_MARGIN: Final = timedelta(hours=3)
#: G14 (A6 section 11): native IS exports warm up from 2023-11-20 (H1) / 2023-12-18 (M15) / 2023-12-26 (M5) SERVER
#: time and native parity read those bars as indicator warm-up up to the in-sample start. Not derivable from DB rows
#: (native parity reports are not stored), so recorded here; UTC widened by the server margin, clipped at V's end.
NATIVE_IS_WARMUP: Final = (
    {"id": "native-is-warmup-h1", "timeframe": "H1", "server_from": "2023-11-20T00:00:00",
     "server_to": "2024-01-01T00:00:00"},
    {"id": "native-is-warmup-m15", "timeframe": "M15", "server_from": "2023-12-18T00:00:00",
     "server_to": "2024-01-01T00:00:00"},
    {"id": "native-is-warmup-m5", "timeframe": "M5", "server_from": "2023-12-26T00:00:00",
     "server_to": "2024-01-01T00:00:00"},
)  # fmt: skip


class ReadRangeRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def _touches_v_or_embargo(lo: datetime, hi: datetime) -> bool:
    if hi <= lo:
        return False
    return bool(spans.validation_spans_touched(lo, hi)) or (EMBARGO[0] < hi and lo < EMBARGO[1])


def read_range_problem(read_start: datetime | str, read_end: datetime | str, *,
                       window_start: datetime | str | None = None) -> tuple[str, str] | None:  # fmt: skip
    """(code, detail) when a NEW non-validation read range ``[read_start, read_end)`` touches V or the embargo, else
    None. ``window_start``: where the evaluated window begins (the part before it is warm-up)."""
    lo, hi = spans._aware(read_start), spans._aware(read_end)
    if not _touches_v_or_embargo(lo, hi):
        return None
    if window_start is not None:
        start = spans._aware(window_start)
        if (
            lo < start
            and _touches_v_or_embargo(lo, min(start, hi))
            and not _touches_v_or_embargo(start, hi)
        ):
            return (
                "warmup_in_validation_span",
                f"the warm-up {lo.isoformat()} .. {start.isoformat()} reads validation or embargo bars (G14)",
            )
    return (
        "validation_span_refused",
        f"the read range {lo.isoformat()} .. {hi.isoformat()} touches validation or embargo data",
    )


def check_read_range(read_start: datetime | str, read_end: datetime | str, *,
                     window_start: datetime | str | None = None) -> None:  # fmt: skip
    found = read_range_problem(read_start, read_end, window_start=window_start)
    if found is not None:
        raise ReadRangeRefused(*found)


# ---------------------------------------------------------------------------- (b) the exposure scan
def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _record(
    kind: str, ref: str, start: datetime, end: datetime, source: str, **extra: Any
) -> dict[str, Any]:
    return {"id": f"{kind}:{ref}", "kind": kind, "ref": ref, "start": _iso(start), "end": _iso(end),
            "source": source, **extra}  # fmt: skip


def _server_range(first: datetime, last: datetime) -> tuple[datetime, datetime]:
    return spans._aware(first) - SERVER_MARGIN, spans._aware(last) + SERVER_MARGIN


def _find(obj: Any, key: str) -> list[Any]:
    if isinstance(obj, Mapping):
        return ([obj[key]] if key in obj else []) + [x for v in obj.values() for x in _find(v, key)]
    if isinstance(obj, list):
        return [x for v in obj for x in _find(v, key)]
    return []


def documented_exposures() -> list[dict[str, Any]]:
    out = []
    for item in NATIVE_IS_WARMUP:
        lo, hi = _server_range(
            datetime.fromisoformat(item["server_from"]), datetime.fromisoformat(item["server_to"])
        )
        out.append(_record("native_warmup", item["id"], lo, min(hi, WINDOWS[1][2]), "documented constant "
                           "(A6 section 11, G14): native IS export indicator warm-up", timeframe=item["timeframe"],
                           server_from=item["server_from"]))  # fmt: skip
    return out


def _dataset_ranges(session: Session) -> dict[str, tuple[datetime, datetime]]:
    from maq_api.services import config_versions as cv
    from maq_api.services import research_datasets

    out: dict[str, tuple[datetime, datetime]] = {}
    for d in cv.documents(session, research_datasets.KIND):
        c = cv.get_version(session, research_datasets.KIND, d["key"], d["latest_version"]).content
        time = c.get("time") or {}
        if time.get("first_utc") and time.get("last_utc"):
            out[str(c["sha256"])] = (spans._aware(time["first_utc"]) - SERVER_MARGIN,
                                     spans._aware(time["last_utc"]) + SERVER_MARGIN)  # fmt: skip
        else:
            interval = c.get("interval_server") or {}
            first, last = interval.get("first_bar_server"), interval.get("last_bar_server")
            if first and last:  # server time, no verified rule: the 3 h margin on each side
                out[str(c["sha256"])] = _server_range(datetime.fromisoformat(str(first)),
                                                      datetime.fromisoformat(str(last)))  # fmt: skip
    return out


def collect(session: Session) -> list[dict[str, Any]]:
    """Every recorded read of market data (all spans; ``scan`` keeps the V overlaps)."""
    from maq_api.db.models import (
        CampaignJob,
        FactoryCampaign,
        FactoryDataset,
        FactoryTrial,
        ResearchEvidence,
        ResearchJob,
    )

    out: list[dict[str, Any]] = []
    ranges = _dataset_ranges(session)
    for sha, (lo, hi) in sorted(ranges.items()):
        out.append(
            _record("integrity_read", sha, lo, hi, "registered research dataset (admission read)")
        )
    roles: dict[str, set[str]] = {}
    try:
        with session.begin_nested():
            for job_id, role in session.execute(select(CampaignJob.job_id, CampaignJob.role)):
                roles.setdefault(str(job_id), set()).add(str(role))
    except SQLAlchemyError:
        roles = {}
    job_kinds: dict[str, str] = {}
    for job in session.scalars(
        select(ResearchJob).order_by(ResearchJob.created_at, ResearchJob.id)
    ):
        spec = job.spec or {}
        window = spec.get("window") or {}
        if not window.get("start") or not window.get("end"):
            continue
        w_start, w_end = spans._aware(window["start"]), spans._aware(window["end"])
        bars = ((job.result or {}).get("bars") or {}) if isinstance(job.result, Mapping) else {}
        if bars.get("first"):
            lo, basis = spans._aware(bars["first"]), "recorded first warm-up bar"
        elif spec.get("dataset") in ranges:
            lo, basis = (
                min(ranges[spec["dataset"]][0], w_start),
                "registered dataset start (warm-up unrecorded)",
            )
        else:
            lo, basis = w_start, "window only (warm-up and dataset range unrecorded)"
        mine = roles.get(job.id, set())
        if job.kind == "screen":
            kind = "selection" if spec.get("purpose") == "selection" else "optimization"
        elif "optimization" in mine:
            kind = "optimization"
        elif "robustness" in mine and not mine & {"development", "recovery", "retry"}:
            kind = "robustness"
        else:
            kind = "development_backtest"
        job_kinds[job.spec_sha256] = kind
        # the whole read range (warm-up included) takes the job's kind: an engine warm-up is a development read
        out.append(_record(kind, job.id, lo, w_end, f"research job ({job.state})", read_basis=basis,
                           job_spec_sha256=job.spec_sha256, window_start=_iso(w_start)))  # fmt: skip
    for row in session.scalars(select(ResearchEvidence).order_by(ResearchEvidence.evidence_id)):
        kind = "learning" if row.learning_eligible else job_kinds.get(str(row.job_spec_sha256 or ""),
                                                                     "development_backtest")  # fmt: skip
        out.append(_record(kind, row.evidence_id, spans._aware(row.window_start), spans._aware(row.window_end),
                           f"research evidence ({row.source})"))  # fmt: skip
        if row.source == "mt5_native_tester":
            for first in _find(row.manifest or {}, "first_m1_bar_utc"):
                try:
                    lo = spans._aware(str(first))
                except ValueError:
                    continue
                if lo < spans._aware(row.window_start):
                    out.append(_record("native_warmup", f"{row.evidence_id}:warmup", lo,
                                       spans._aware(row.window_start), "native tester run warm-up (EA)"))  # fmt: skip
    used = set(
        session.scalars(select(FactoryTrial.dataset_id).where(FactoryTrial.dataset_id.is_not(None)))
    )
    campaign_sets = set(session.scalars(select(FactoryCampaign.dataset_id)))
    for d in session.scalars(select(FactoryDataset).order_by(FactoryDataset.id)):
        lo, hi = _server_range(d.first_bar, d.last_bar)
        if d.id in campaign_sets:
            out.append(
                _record(
                    "generation",
                    d.id,
                    lo,
                    hi,
                    "factory dataset of an AI campaign (research context)",
                )
            )
        if d.id in used:
            out.append(
                _record("development_backtest", d.id, lo, hi, "factory dataset used by trials")
            )
        if d.id not in used and d.id not in campaign_sets:
            out.append(_record("integrity_read", d.id, lo, hi, "registered factory dataset"))
    return out + documented_exposures()


def classify_overlaps(records: Iterable[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """window id -> the records overlapping it (clipped), by window."""
    out: dict[str, list[dict[str, Any]]] = {w: [] for w, _, _ in WINDOWS}
    for r in records:
        lo, hi = spans._aware(r["start"]), spans._aware(r["end"])
        for w, a, b in WINDOWS:
            if lo < b and a < hi:
                out[w].append(
                    {**r, "overlap": {"start": _iso(max(lo, a)), "end": _iso(min(hi, b))}}
                )
    return out


def decide(overlaps: Mapping[str, Sequence[Mapping[str, Any]]],
           acknowledged: Iterable[str] = ()) -> dict[str, Any]:  # fmt: skip
    """Per window: ``eligible`` under ``EXPOSURE_RULE`` with the blocking and unacknowledged records listed."""
    acks = set(acknowledged)
    out: dict[str, Any] = {}
    for w, rows in overlaps.items():
        blocking = sorted({r["id"] for r in rows if r["kind"] in BLOCKING})
        need = sorted({r["id"] for r in rows if r["kind"] in ACKNOWLEDGE})
        missing = [i for i in need if i not in acks]
        counts = {k: sum(1 for r in rows if r["kind"] == k) for k in KINDS}
        out[w] = {"eligible": not blocking and not missing, "blocking": blocking,
                  "acknowledgement_required": need, "unacknowledged": missing, "counts": counts}  # fmt: skip
    return out


def scan(session: Session) -> dict[str, Any]:
    """The exposure scan of V1 / V2 (``techi-validation-exposure/1``); read only, deterministic for the same rows."""
    overlaps = classify_overlaps(collect(session))
    body = {"format": FORMAT, "rule": EXPOSURE_RULE, "windows": [{"id": w, "start": _iso(a), "end": _iso(b)}
                                                                  for w, a, b in WINDOWS],
            "register_sha256": spans.REGISTER_SHA256, "overlaps": overlaps,
            "decision_without_acknowledgement": decide(overlaps)}  # fmt: skip
    return {
        **body,
        "sha256": hashlib.sha256(
            json.dumps(body, sort_keys=True, default=str).encode()
        ).hexdigest(),
    }

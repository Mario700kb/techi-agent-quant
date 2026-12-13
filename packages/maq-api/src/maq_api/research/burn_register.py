"""F12 (SF2.2, audit 2026-12-13): the window exposure / burn register ``techi-window-burn-register/1`` (read only,
DERIVED on every read from the recorded reads; nothing is stored, no gate, span, N or verdict changes).

Repeated feedback from the same development windows (the 2024 search partition, the 2025 selection partition before
2025-09-25, the burned factory out-of-sample span) can adapt the search to one regime. The register tags every
registered window with how often it was read and for what, so a reused window is never presented as fresh and every
independent read (V1, V2, the hold-out) can be checked for disjointness from the reused ones.

Windows (``WINDOWS``; boundaries are the registered constants: ``spans.SPANS``, ``validation_protocol.WINDOWS`` and the
SF2 partition boundary ``evolution.controller.SEARCH_END`` = 2025-01-01, OD-SF2-03):

* ``dev-search-2024``      [2024-01-01, 2025-01-01)            role ``search``
* ``dev-selection-2025``   [2025-01-01, 2025-09-25T09:40)      role ``selection``
* ``factory-oos-burned``   [2025-09-25T09:45, 2026-08-10)      role ``veto_only`` (span C, already burned)
* ``histdata-d-2018-2021`` [2018-01-01, 2021-12-31)            role ``development_robustness``
* ``V1`` / ``V2``          validation_protocol.WINDOWS          role ``independent_validation`` (one look per version)
* ``holdout``              [2026-08-10, open)                   role ``holdout`` (never read here)

Reads come from ``validation_exposure.collect`` (research jobs with their warm-up, accepted evidence, factory datasets,
registered datasets, documented native warm-ups) plus the recorded looks: SF2 selection looks
(``evolution_generations`` kind ``selection``), validation claims and hold-out claims (counts only). Tags:

* ``unused`` (no selection-relevant read), ``used_once``, ``repeatedly_used`` (two or more selection-relevant reads,
  ``SELECTION_KINDS``) and ``burned`` (span status ``burned``);
* an independent window is ``independent_read_eligible`` only when no selection-relevant read overlaps it; its looks
  are listed separately (a look is the evaluation itself, not a contamination);
* ``disjointness``: every reused window is checked against every independent window (static boundaries) and every
  selection-relevant read overlapping an independent window is listed (the G14 exposure rule still decides).

The register is a report: it does not block anything by itself (gates and the G14 eligibility rule are unchanged).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from maq_api.research import spans
from maq_api.research import validation_protocol as vp

FORMAT: Final = "techi-window-burn-register/1"
#: OD-SF2-03 partition boundary (equal to ``evolution.controller.SEARCH_END``; asserted by the tests)
SEARCH_END: Final = datetime(2025, 1, 1, tzinfo=UTC)
SELECTION_KINDS: Final = ("generation", "optimization", "learning", "selection", "development_backtest",
                          "robustness")  # fmt: skip
INDEPENDENT_ROLES: Final = ("independent_validation", "holdout")


def _t(text_: str) -> datetime:
    return datetime.fromisoformat(text_).replace(tzinfo=UTC)


def _span(span_id: str) -> spans.Span:
    return next(s for s in spans.SPANS if s.id == span_id)


def windows() -> list[dict[str, Any]]:
    """The registered windows (derived from the reviewed constants)."""
    dev, oos, hist, hold = (_span("xauusd-factory-is"), _span("xauusd-factory-oos"), _span("xauusd-histdata-d"),
                            _span("xauusd-holdout"))  # fmt: skip
    out = [
        {"id": "dev-search-2024", "role": "search", "span": dev.id, "start": dev.start, "end": SEARCH_END,
         "status": dev.status},
        {"id": "dev-selection-2025", "role": "selection", "span": dev.id, "start": SEARCH_END, "end": dev.end,
         "status": dev.status},
        {"id": "factory-oos-burned", "role": "veto_only", "span": oos.id, "start": oos.start, "end": oos.end,
         "status": oos.status},
        {"id": "histdata-d-2018-2021", "role": "development_robustness", "span": hist.id, "start": hist.start,
         "end": hist.end, "status": hist.status},
    ]  # fmt: skip
    v_span = next(s for s in spans.SPANS if s.span_class == "V")
    out += [{"id": w, "role": "independent_validation", "span": v_span.id, "start": a, "end": b,
             "status": v_span.status} for w, a, b in vp.WINDOWS]  # fmt: skip
    out.append(
        {
            "id": "holdout",
            "role": "holdout",
            "span": hold.id,
            "start": hold.start,
            "end": hold.end,
            "status": hold.status,
        }
    )
    return out


def _overlaps(a0: datetime, a1: datetime | None, b0: datetime, b1: datetime | None) -> bool:
    far = datetime.max.replace(tzinfo=UTC)
    return a0 < (b1 or far) and b0 < (a1 or far)


def _count(session: Session, sql: str) -> int | None:
    try:
        with session.begin_nested():
            return int(session.execute(text(sql)).scalar_one())
    except SQLAlchemyError:
        return None


def _looks(session: Session) -> dict[str, int | None]:
    from maq_api.db.models import ConfigVersion, EvolutionGeneration

    try:
        with session.begin_nested():
            selection = int(session.scalar(select(func.count()).select_from(EvolutionGeneration)
                                           .where(EvolutionGeneration.kind == "selection")) or 0)  # fmt: skip
            rows = session.execute(select(ConfigVersion.doc_key, ConfigVersion.content)
                                   .where(ConfigVersion.kind == "validation_evaluation")).all()  # fmt: skip
    except SQLAlchemyError:
        return {
            "selection": None,
            "validation_claims": None,
            "holdout_claims": _count(session, "SELECT count(*) FROM strategy_holdout_evaluations"),
        }
    claims = {k for k, c in rows if (c or {}).get("record") == "claim"}
    return {
        "selection": selection,
        "validation_claims": len(claims),
        "holdout_claims": _count(session, "SELECT count(*) FROM strategy_holdout_evaluations"),
    }


def register(session: Session) -> dict[str, Any]:
    """The burn register (deterministic for the same rows; read only)."""
    from maq_api.research import validation_exposure as vx

    reads = vx.collect(session)
    looks = _looks(session)
    entries: list[dict[str, Any]] = []
    for w in windows():
        hits = [
            r
            for r in reads
            if _overlaps(spans._aware(r["start"]), spans._aware(r["end"]), w["start"], w["end"])
        ]
        counts = {k: sum(1 for r in hits if r["kind"] == k) for k in vx.KINDS}
        relevant = sorted({r["id"] for r in hits if r["kind"] in SELECTION_KINDS})
        window_looks: dict[str, int | None] = {}
        if w["role"] == "selection":
            window_looks["sf2_selection_looks"] = looks["selection"]
        if w["role"] == "independent_validation":
            window_looks["validation_claims"] = looks["validation_claims"]
        if w["role"] == "holdout":
            window_looks["holdout_claims"] = looks["holdout_claims"]
        uses = len(relevant) + int(window_looks.get("sf2_selection_looks") or 0)
        if w["role"] in INDEPENDENT_ROLES:
            tag = "exposed" if relevant else "independent"
        elif w["status"] == "burned":
            tag = "burned"
        else:
            tag = "unused" if uses == 0 else ("used_once" if uses == 1 else "repeatedly_used")
        entries.append({
            "id": w["id"], "role": w["role"], "span": w["span"], "span_status": w["status"],
            "start": w["start"].isoformat(), "end": None if w["end"] is None else w["end"].isoformat(),
            "tag": tag, "selection_relevant_reads": len(relevant), "reads_by_kind": counts, "looks": window_looks,
            "independent_read_eligible": w["role"] in INDEPENDENT_ROLES and not relevant,
            "read_ids": relevant[:200],
        })  # fmt: skip
    reused = [e for e in entries if e["role"] not in INDEPENDENT_ROLES]
    independent = [e for e in entries if e["role"] in INDEPENDENT_ROLES]
    static = [{"reused": r["id"], "independent": i["id"]} for r in reused for i in independent
              if _overlaps(_t(r["start"][:19]), None if r["end"] is None else _t(r["end"][:19]),
                           _t(i["start"][:19]), None if i["end"] is None else _t(i["end"][:19]))]  # fmt: skip
    contaminating = {i["id"]: i["read_ids"] for i in independent if i["read_ids"]}
    body = {"format": FORMAT, "register_sha256": spans.active_register_sha256(), "windows": entries,
            "disjointness": {"static_overlaps": static, "selection_reads_in_independent_windows": contaminating,
                             "disjoint": not static and not contaminating},
            "notice": "a derived report: gates, spans, N_sel / N_raw and the G14 eligibility rule are unchanged"}  # fmt: skip
    return {
        **body,
        "sha256": hashlib.sha256(
            json.dumps(body, sort_keys=True, default=str).encode()
        ).hexdigest(),
    }


def tags(register_view: Mapping[str, Any]) -> dict[str, str]:
    return {e["id"]: e["tag"] for e in register_view.get("windows") or []}


def repeated(register_view: Mapping[str, Any]) -> Sequence[str]:
    return [
        e["id"]
        for e in register_view.get("windows") or []
        if e["tag"] in ("repeatedly_used", "burned")
    ]

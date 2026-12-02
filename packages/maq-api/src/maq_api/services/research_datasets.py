"""A6: the immutable historical dataset register (``config_versions`` kind ``research_dataset``, library mode).

One document per dataset (key ``ds-<sha256[:16]>``): its ``techi-dataset/1`` manifest. Registration is a HOST command
(``maq-api research dataset-register``, dry run by default): data never arrive through a web upload. The bytes are kept
content-addressed in the research evidence store when one is configured. Re-registering the same bytes changes nothing;
a corrected manifest (e.g. a verified time-zone rule supplied later) is a new version, never an edit.

Exposure for the classification proposal comes from what the program recorded itself: factory datasets used by trials
(their first/last bar, server time taken as UTC±3 h conservatively) and the windows of accepted research evidence.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryDataset, FactoryTrial, ResearchEvidence
from maq_api.permissions import Permission
from maq_api.research import datasets
from maq_api.services import config_versions as cv

KIND: Final = "research_dataset"


def key_for(sha: str) -> str:
    return f"ds-{sha[:16]}"


def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if content.get("format") != datasets.FORMAT or not isinstance(content.get("sha256"), str):
        raise cv.VersionError(422, "invalid_dataset", "not a techi-dataset/1 manifest", "format")
    if (content.get("classification") or {}).get("operator_decision_required") is not True:
        raise cv.VersionError(422, "invalid_dataset", "a classification is a proposal until the operator decides",
                              "classification")  # fmt: skip
    return content


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Historical datasets",
                               permission=Permission.CONFIGURE))  # fmt: skip


def exposure(session: Session) -> list[dict[str, Any]]:
    """Every recorded use of market data by this program (conservative windows: server time ± 3 h)."""
    margin = timedelta(hours=3)
    used = set(
        session.scalars(select(FactoryTrial.dataset_id).where(FactoryTrial.dataset_id.is_not(None)))
    )
    out = [{"kind": "factory_dataset", "ref": d.id, "start": (d.first_bar - margin).isoformat(),
            "end": (d.last_bar + margin).isoformat(), "used_by_trials": d.id in used}
           for d in session.scalars(select(FactoryDataset))]  # fmt: skip
    out += [{"kind": "research_evidence", "ref": r.evidence_id, "start": r.window_start.isoformat(),
             "end": r.window_end.isoformat()} for r in session.scalars(select(ResearchEvidence))]  # fmt: skip
    return out


def register(session: Session, actor: str, manifest: dict[str, Any]) -> dict[str, Any]:
    row = cv.propose(
        session, actor, KIND, key_for(manifest["sha256"]), manifest, note="dataset registered"
    )
    return cv.view(row, with_content=False)


def listing(session: Session) -> list[dict[str, Any]]:
    out = []
    for d in cv.documents(session, KIND):
        c = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        out.append({"key": d["key"], "version": d["latest_version"], "sha256": c["sha256"], "symbol": c.get("symbol"),
                    "timeframe": c.get("timeframe"), "source": c.get("source"), "broker": c.get("broker"),
                    "rows": c.get("rows"), "interval_server": c.get("interval_server"), "time": c.get("time"),
                    "quality": c.get("quality"), "years": (c.get("coverage") or {}).get("years"),
                    "classification": c.get("classification"), "prices": c.get("prices")})  # fmt: skip
    return out


def manifest(session: Session, key: str) -> dict[str, Any] | None:
    latest = cv.latest_version(session, KIND, key)
    return None if latest == 0 else dict(cv.get_version(session, KIND, key, latest).content)

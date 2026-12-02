"""OD-09: immutable validator results (``techi-validation-result/1``) recorded per evidence record (``config_versions``
kind ``research_validation``, library mode: a re-validation is a new version; nothing is overwritten).

A result is accepted only when it is bound to the evidence it claims to reproduce: its ``validation_id`` recomputes,
its ``expected.json`` input hashes to the ``result.json`` entry of that evidence's manifest, and its job input hashes to
the manifest's ``job.json``. A ``reproduced`` verdict is the reproduction requirement of doc 15 §9 (L-1), never a
qualification; validation-purpose results never reach strategy generation (OD-18).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.db.models import ResearchEvidence
from maq_api.permissions import Permission
from maq_api.services import config_versions as cv

KIND: Final = "research_validation"
FORMAT: Final = "techi-validation-result/1"
VERDICTS: Final = ("reproduced", "mismatch", "refused", "timeout", "resource_exceeded")


def _canonical(obj: Any) -> bytes:  # research_engine.runner.canonical
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def key_for(evidence_id: str) -> str:
    return f"v-{evidence_id[:40]}"


def _bad(message: str, field: str = "result") -> cv.VersionError:
    return cv.VersionError(422, "invalid_validation", message, field)


def _validate(content: dict[str, Any], session: Session) -> dict[str, Any]:
    if set(content) != {"evidence_id", "result"}:
        raise _bad("{evidence_id, result}", "content")
    evidence_id, result = content["evidence_id"], content["result"]
    row = session.get(ResearchEvidence, str(evidence_id))
    if row is None:
        raise _bad("the evidence is not accepted evidence", "evidence_id")
    if not isinstance(result, dict) or result.get("format") != FORMAT:
        raise _bad("not a techi-validation-result/1 document")
    if result.get("verdict") not in VERDICTS:
        raise _bad("unknown verdict")
    body = {k: v for k, v in result.items() if k != "validation_id"}
    if hashlib.sha256(_canonical(body)).hexdigest() != result.get("validation_id"):
        raise _bad("validation_id does not recompute (the document was changed)")
    files = (row.manifest or {}).get("files") or {}
    inputs = result.get("inputs") or {}
    if row.source != "docker_engine":
        raise _bad(
            "only Docker engine evidence can be reproduced by the validator (native runs stay manual)",
            "evidence_id",
        )
    if inputs.get("expected.json") != (files.get("result.json") or {}).get("sha256"):
        raise _bad("the expected result is not this evidence's result.json")
    if inputs.get("job.json") != (files.get("job.json") or {}).get("sha256"):
        raise _bad("the job is not this evidence's job.json")
    return content


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Research validations",
                               permission=Permission.CONFIGURE))  # fmt: skip


def record(
    session: Session, actor: str, evidence_id: str, result: dict[str, Any]
) -> dict[str, Any]:
    row = cv.propose(session, actor, KIND, key_for(evidence_id), {"evidence_id": evidence_id, "result": result},
                     note=f"validator result: {result.get('verdict')}")  # fmt: skip
    return cv.view(row)


def latest(session: Session) -> dict[str, dict[str, Any]]:
    """evidence id -> the latest recorded validator result (summary)."""
    out: dict[str, dict[str, Any]] = {}
    for d in cv.documents(session, KIND):
        content = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        r = content["result"]
        out[content["evidence_id"]] = {"verdict": r.get("verdict"), "purpose": r.get("purpose"),
                                       "validation_id": r.get("validation_id"), "finished_at": r.get("finished_at"),
                                       "image": r.get("image"), "resources": r.get("resources"),
                                       "versions": d["latest_version"]}  # fmt: skip
    return out

"""Market Intelligence: the immutable feature-file register (``config_versions`` kind ``research_feature_dataset``).

One document per file (key ``fs-<sha256[:16]>``): the verified header of its ``techi-feature-file/1`` (instruments, row
hashes, spans, protected boundary, feature set) and the file sha256. Registration is a HOST command
(``maq-api research-data feature-register``, dry run by default): data never arrive through a web upload. Every
declared span must be wholly class D in the span register (no unclassified part; never V, C or H). ``stage_inputs``
copies a registered file into the research store only when its bytes hash to the registered sha256.
"""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.features import featurefile
from maq_api.permissions import Permission
from maq_api.research import jobs, spans
from maq_api.services import config_versions as cv

KIND: Final = "research_feature_dataset"


def key_for(sha: str) -> str:
    return f"fs-{sha[:16]}"


def span_problems(declared: list[list[str]]) -> list[str]:
    out = []
    for a, b in declared:
        found = spans.classify(a, b)
        if found["span_class"] != "D" or found["unclassified_part"]:
            out.append(f"span {a} .. {b} is {found['span_class']} (unclassified part: {found['unclassified_part']})")
    return out


def inspect(raw: bytes) -> dict[str, Any]:
    """The registration content of a feature file (``FeatureFileError`` / ``ValueError`` when it is not acceptable)."""
    sha = featurefile.sha256(raw)
    header, series = featurefile.parse(raw, expected_sha256=sha, protected_from=jobs.PROTECTED_FROM)
    problems = span_problems(list(header.get("spans") or []))
    if problems:
        raise ValueError("; ".join(problems))
    return {**header, "sha256": sha, "bytes": len(raw), "rows": {k: len(v.rows) for k, v in series.items()}}


def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if content.get("format") != featurefile.FORMAT or not isinstance(content.get("sha256"), str):
        raise cv.VersionError(422, "invalid_feature_dataset", "not a techi-feature-file/1 header", "format")
    problems = span_problems(list(content.get("spans") or []))
    if problems:
        raise cv.VersionError(422, "invalid_feature_dataset", "; ".join(problems), "spans")
    return content


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Research feature files",
                               permission=Permission.CONFIGURE))  # fmt: skip


def register(session: Session, actor: str, content: dict[str, Any]) -> dict[str, Any]:
    row = cv.propose(session, actor, KIND, key_for(content["sha256"]), content, note="feature file registered")
    return cv.view(row, with_content=False)


def registered(session: Session) -> dict[str, dict[str, Any]]:
    """sha256 -> latest registered header (for ``stage_inputs``)."""
    out = {}
    for d in cv.documents(session, KIND):
        c = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        out[str(c["sha256"])] = {"key": d["key"], **{k: c.get(k) for k in ("feature_set", "params_sha256",
                                                                          "proxy_format", "spans", "rows")}}  # fmt: skip
    return out

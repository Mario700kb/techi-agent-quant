"""F03 (SF2.2, audit 2026-12-13): the mandatory operator authorization of an independent-validation look,
``techi-validation-authorization/1`` (``config_versions`` kind ``validation_authorization``; library mode: immutable,
append-only versions, nothing edited or deleted).

Before this, ``validation_evaluations.claim`` / ``evaluate`` never required the G14 eligibility assessment
(``research.validation_eligibility.assess``) or an operator decision on it. Now a claim (the one-time, irreversible
V look) is refused unless an APPROVED authorization exists that is bound to EXACTLY the inputs the claim would use:

* the immutable strategy version id and the canonical sha256 of its registered specification and of the protocol's
  parameters;
* the frozen protocol sha256 (``techi-validation-protocol/1``) and the aggregation / pooling rule sha256;
* the development and robustness evidence of the version (every non-synthetic ``research_evidence`` record: id, bundle
  sha256, job specification sha256, engine sha256) and the development screen status;
* the registered dataset manifests of the V1 / V2 exports (dataset sha256 and ``manifest_sha256``);
* the research engine identity (``research_engine.runner.engine_source_sha256``) and the G2 benchmark methodology
  identifier (``techi-random-benchmark/1``);
* the active span register sha256, the protocol's evaluation register sha256 and the V exposure scan sha256
  (``validation_exposure.scan``: a new read overlapping V invalidates the approval);
* the eligibility assessment itself (``techi-validation-eligibility/1``: sha256 of its canonical body; it must name the
  protocol, have no failing criterion and be ``eligible_for_operator_review``);
* the approving operator (``approved_by``, an enrolled admin: ``config_versions.check_permission``) and the time of the
  decision, with an expiry (at most ``MAX_TTL``).

Every bound input is RECOMPUTED at the claim from the database and the code (never taken from the caller); any
difference is ``authorization_stale`` with the changed fields listed. A document's records, oldest first:
``approval`` -> ``consumed`` (written in the SAME transaction as the claim, conditional on the approval still being
the latest version: an optimistic insert on the unique ``(kind, doc_key, version)``) or ``revocation``. A consumed,
revoked, expired, wrong-version or stale approval never authorizes anything; a new approval (a new version) is needed.
Two concurrent claims both target the same next version of this document AND version 1 of the validation document:
exactly one insert can succeed, the other is refused (``authorization_changed`` / ``validation_already_claimed``).

Nothing here runs a window or reads a protected bar. The approval document carries the key ``validation`` so the
research firewall refuses it for every generator-facing payload.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryStrategyVersion, ResearchEvidence
from maq_api.permissions import Permission
from maq_api.research import spans
from maq_api.research import validation_protocol as vp
from maq_api.services import config_versions as cv

KIND: Final = "validation_authorization"
FORMAT: Final = "techi-validation-authorization/1"
BINDING_FORMAT: Final = "techi-validation-authorization-binding/1"
RECORDS: Final = ("approval", "consumed", "revocation")
#: G2's gating benchmark methodology (``research_engine.runner``: ``techi-random-benchmark/1``; v2 is diagnostic only)
BENCHMARK_METHODOLOGY: Final = "techi-random-benchmark/1"
DEFAULT_TTL: Final = timedelta(hours=72)
MAX_TTL: Final = timedelta(days=7)
#: the bound fields (in the order they are compared and reported)
BOUND: Final = ("strategy_version", "spec_sha256", "parameters_sha256", "protocol_sha256", "aggregation_rule_sha256",
                "evidence", "development", "datasets", "engine_sha256", "benchmark_methodology",
                "span_register_sha256", "evaluation_register_sha256", "exposure_scan_sha256",
                "eligibility")  # fmt: skip


class AuthorizationRefused(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def key_for(version: str) -> str:
    return f"va-{version[:40]}"


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: Any) -> datetime:
    when = (
        value
        if isinstance(value, datetime)
        else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    )
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _bad(message: str, field: str = "authorization") -> cv.VersionError:
    return cv.VersionError(422, "invalid_validation_authorization", message, field)


# ---------------------------------------------------------------------------- the bound inputs
def assessment_sha256(assessment: Mapping[str, Any]) -> str:
    return vp.sha256_of(dict(assessment))


def _eligibility(assessment: Mapping[str, Any] | None, protocol_sha: str) -> dict[str, Any]:
    """The eligibility assessment's identity, refused unless it is an eligible assessment of THIS protocol."""
    from maq_api.research import validation_eligibility as ve

    if not isinstance(assessment, Mapping):
        raise AuthorizationRefused("eligibility_missing", "an eligibility assessment is required")
    if assessment.get("format") != ve.FORMAT:
        raise AuthorizationRefused("eligibility_invalid", f"not a {ve.FORMAT} assessment")
    if assessment.get("protocol_sha256") != protocol_sha:
        raise AuthorizationRefused(
            "eligibility_wrong_protocol", "the assessment names another protocol"
        )
    if assessment.get("failing") or assessment.get("eligible_for_operator_review") is not True:
        raise AuthorizationRefused("eligibility_not_eligible",
                                   f"failing criteria: {list(assessment.get('failing') or [])}")  # fmt: skip
    return {"format": ve.FORMAT, "sha256": assessment_sha256(assessment),
            "exposure_scan_sha256": (assessment.get("exposure") or {}).get("scan_sha256"),
            "register_sha256": assessment.get("register_sha256")}  # fmt: skip


def _evidence(session: Session, version: str) -> list[dict[str, Any]]:
    rows = session.scalars(select(ResearchEvidence).where(ResearchEvidence.strategy_version == version)
                           .order_by(ResearchEvidence.evidence_id))  # fmt: skip
    return [{"evidence_id": r.evidence_id, "bundle_sha256": r.bundle_sha256, "job_spec_sha256": r.job_spec_sha256,
             "engine_sha256": r.engine_sha256} for r in rows
            if r.data_authorization != "synthetic"]  # fmt: skip


def _datasets(session: Session, protocol: Mapping[str, Any]) -> dict[str, Any]:
    """Per window: the protocol's dataset sha256 and the registered manifest's ``manifest_sha256`` (recomputed)."""
    from maq_api.research import validation_eligibility as ve
    from maq_api.services import research_datasets

    out: dict[str, Any] = {}
    for window_id, _, _ in vp.WINDOWS:
        dataset = vp.window_bounds(protocol, window_id)[2]
        manifest = research_datasets.manifest(session, research_datasets.key_for(dataset))
        if manifest is None:
            raise AuthorizationRefused(
                "dataset_not_registered", f"{window_id}: {dataset[:16]} has no manifest"
            )
        recomputed = ve._manifest_sha(manifest)
        if manifest.get("manifest_sha256") != recomputed or manifest.get("sha256") != dataset:
            raise AuthorizationRefused(
                "dataset_manifest_changed", f"{window_id}: the manifest does not recompute"
            )
        out[window_id] = {"dataset_sha256": dataset, "manifest_sha256": recomputed}
    return out


def _engine_sha256() -> str:
    from research_engine import runner

    return str(runner.engine_source_sha256())


def binding(
    session: Session, protocol: Mapping[str, Any], assessment: Mapping[str, Any] | None
) -> dict[str, Any]:
    """The CURRENT values of every bound input (recomputed from the database and the code; never from the caller
    except the assessment, whose own identity and the protocol it names are checked). Raises ``AuthorizationRefused``
    when an input is missing or invalid."""
    from maq_api.factory.spec import load as load_spec
    from maq_api.research import validation_exposure as vx
    from maq_api.services import validation_evaluations as vals

    try:
        protocol_sha = vp.verify(protocol)
    except vp.ProtocolError as error:
        raise AuthorizationRefused(error.code, str(error)) from error
    version = str(protocol["strategy_version"])
    registered = session.get(FactoryStrategyVersion, version)
    if registered is None:
        raise AuthorizationRefused(
            "unknown_strategy_version", "only a registered, immutable version is validated"
        )
    try:
        computed = load_spec(dict(protocol["parameters"])).version_id()
    except ValueError as error:
        raise AuthorizationRefused("invalid_parameters", str(error)[:200]) from error
    if computed != version:
        raise AuthorizationRefused(
            "wrong_strategy_version", "the parameters are not the strategy version's"
        )
    development = vals.development_candidate(session, version)
    eligibility = _eligibility(assessment, protocol_sha)
    scan_sha = vx.scan(session)["sha256"]
    body = {
        "format": BINDING_FORMAT, "strategy_version": version, "spec_sha256": vp.sha256_of(dict(registered.spec)),
        "parameters_sha256": vp.sha256_of(dict(protocol["parameters"])), "protocol_sha256": protocol_sha,
        "aggregation_rule_sha256": vp.aggregation_rule_sha256(), "evidence": _evidence(session, version),
        "development": {"status": development["status"], "stage": development.get("stage"),
                        "policy": development.get("policy")},
        "datasets": _datasets(session, protocol), "engine_sha256": _engine_sha256(),
        "benchmark_methodology": BENCHMARK_METHODOLOGY,
        "span_register_sha256": spans.active_register_sha256(),
        "evaluation_register_sha256": protocol.get("evaluation_register_sha256"),
        "exposure_scan_sha256": scan_sha, "eligibility": eligibility,
    }  # fmt: skip
    if eligibility["exposure_scan_sha256"] != scan_sha:
        raise AuthorizationRefused(
            "eligibility_stale", "the assessment's exposure scan is not the current scan"
        )
    return {**body, "binding_sha256": vp.sha256_of(body)}


def changed_fields(approved: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    return [k for k in BOUND if vp.canonical(approved.get(k)) != vp.canonical(current.get(k))]


# ---------------------------------------------------------------------------- the record kind
def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if set(content) != {"format", "record", "validation"} or content.get("format") != FORMAT:
        raise _bad("{format, record, validation} of techi-validation-authorization/1", "content")
    if content["record"] not in RECORDS or not isinstance(content["validation"], dict):
        raise _bad("unknown record")
    body = content["validation"]
    if content["record"] == "approval":
        bound = body.get("binding")
        if not isinstance(bound, dict) or bound.get("format") != BINDING_FORMAT:
            raise _bad("an approval carries its binding", "binding")
        inner = {k: v for k, v in bound.items() if k != "binding_sha256"}
        if vp.sha256_of(inner) != bound.get("binding_sha256"):
            raise _bad("the binding sha256 does not recompute", "binding")
        if body.get("decision") != "APPROVED" or not body.get("approved_by"):
            raise _bad("an approval is an APPROVED decision of a named operator", "decision")
        try:
            approved, expires = _aware(body["approved_at"]), _aware(body["expires_at"])
        except (KeyError, ValueError) as error:
            raise _bad("approved_at / expires_at", "expires_at") from error
        if not approved < expires <= approved + MAX_TTL:
            raise _bad(
                f"the expiry is after the approval and at most {MAX_TTL} later", "expires_at"
            )
        if body.get("strategy_version") != bound.get("strategy_version"):
            raise _bad("the approval names another version", "strategy_version")
    elif not isinstance(body.get("approval_version"), int):
        raise _bad("a consumption or revocation names the approval version", "approval_version")
    return content


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Validation authorizations",
                               permission=Permission.CONFIGURE))  # fmt: skip


def records(session: Session, version: str) -> list[dict[str, Any]]:
    """Every version of the version's authorization document (oldest first)."""
    key = key_for(version)
    out = []
    for n in range(1, cv.latest_version(session, KIND, key) + 1):
        row = cv.get_version(session, KIND, key, n)
        out.append({"version": n, "record": row.content["record"], "validation": row.content["validation"],
                    "created_by": row.created_by})  # fmt: skip
    return out


# ---------------------------------------------------------------------------- writes
def approve(
    session: Session,
    actor: str | None,
    protocol: Mapping[str, Any],
    assessment: Mapping[str, Any],
    *,
    ttl: timedelta = DEFAULT_TTL,
    now: datetime | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """The operator's APPROVED decision on the eligibility assessment of ``protocol`` (a new immutable version)."""
    if not timedelta(0) < ttl <= MAX_TTL:
        raise AuthorizationRefused("invalid_expiry", f"the approval lives at most {MAX_TTL}")
    if not actor:
        raise AuthorizationRefused("approver_required", "an enrolled operator approves")
    bound = binding(session, protocol, assessment)
    at = now or _now()
    body = {"strategy_version": bound["strategy_version"], "decision": "APPROVED", "approved_by": actor,
            "approved_at": at.isoformat(), "expires_at": (at + ttl).isoformat(), "binding": bound,
            "assessment": dict(assessment), "note": (note or "")[:200]}  # fmt: skip
    key = key_for(bound["strategy_version"])
    try:
        row = cv.propose(session, actor, KIND, key, {"format": FORMAT, "record": "approval", "validation": body},
                         base_version=cv.latest_version(session, KIND, key), note="validation look approved")  # fmt: skip
    except cv.VersionError as error:
        if error.code == "version_conflict":
            raise AuthorizationRefused(
                "authorization_changed", "the authorization changed meanwhile"
            ) from None
        if error.code == "forbidden":
            raise AuthorizationRefused("approver_not_permitted", error.message) from None
        raise
    return cv.view(row)


def revoke(session: Session, actor: str | None, version: str, reason: str) -> dict[str, Any]:
    rows = records(session, version)
    if not rows or rows[-1]["record"] != "approval":
        raise AuthorizationRefused("nothing_to_revoke", "the latest record is not an open approval")
    body = {"approval_version": rows[-1]["version"], "reason": reason[:200], "revoked_by": actor}
    row = cv.propose(session, actor, KIND, key_for(version), {"format": FORMAT, "record": "revocation",
                     "validation": body}, base_version=len(rows), note="validation approval revoked")  # fmt: skip
    return cv.view(row)


# ---------------------------------------------------------------------------- the check (claim boundary)
def check(
    session: Session, protocol: Mapping[str, Any], *, now: datetime | None = None
) -> dict[str, Any]:
    """The open APPROVED authorization of ``protocol`` whose binding equals the CURRENT inputs, or a refusal:
    ``validation_not_authorized`` (none), ``authorization_revoked`` / ``authorization_consumed`` (the latest record
    closed it), ``authorization_invalid``, ``authorization_wrong_version``, ``authorization_expired``,
    ``authorization_stale`` (a bound input changed). Read only."""
    try:
        version = str(protocol["strategy_version"])
    except (KeyError, TypeError) as error:
        raise AuthorizationRefused("invalid_protocol", "no strategy version") from error
    rows = records(session, version)
    if not rows:
        raise AuthorizationRefused(
            "validation_not_authorized", "no operator approval of an eligibility assessment"
        )
    latest = rows[-1]
    if latest["record"] == "revocation":
        raise AuthorizationRefused("authorization_revoked", "the latest approval was revoked")
    if latest["record"] == "consumed":
        raise AuthorizationRefused(
            "authorization_consumed", "the approval was already used by a claim"
        )
    body = latest["validation"]
    bound = body.get("binding") or {}
    if body.get("approved_by") != latest["created_by"]:
        raise AuthorizationRefused(
            "authorization_invalid", "the approver is not the operator who recorded it"
        )
    if bound.get("strategy_version") != version or body.get("strategy_version") != version:
        raise AuthorizationRefused(
            "authorization_wrong_version", "the approval names another strategy version"
        )
    if bound.get("protocol_sha256") != protocol.get("protocol_sha256"):
        raise AuthorizationRefused(
            "authorization_wrong_version", "the approval names another protocol"
        )
    at = now or _now()
    if not _aware(body["approved_at"]) <= at < _aware(body["expires_at"]):
        raise AuthorizationRefused(
            "authorization_expired", f"valid {body['approved_at']} .. {body['expires_at']}"
        )
    try:
        current = binding(session, protocol, body.get("assessment"))
    except AuthorizationRefused as error:
        raise AuthorizationRefused("authorization_stale", f"{error.code}: {error}") from error
    if current["binding_sha256"] != bound.get("binding_sha256"):
        raise AuthorizationRefused(
            "authorization_stale", f"changed: {', '.join(changed_fields(bound, current))}"
        )
    return {"key": key_for(version), "approval_version": latest["version"], "binding_sha256": current["binding_sha256"],
            "approved_by": body["approved_by"], "approved_at": body["approved_at"],
            "expires_at": body["expires_at"], "format": FORMAT}  # fmt: skip


def consume(
    session: Session, actor: str | None, ref: Mapping[str, Any], claim_key: str
) -> dict[str, Any]:
    """Close the approval ``ref`` (from ``check``) for the claim ``claim_key``: a conditional insert of the next
    version (refused when anything was recorded after the approval: revoked, consumed or re-approved meanwhile)."""
    body = {"approval_version": int(ref["approval_version"]), "binding_sha256": ref["binding_sha256"],
            "claim": claim_key, "consumed_by": actor}  # fmt: skip
    try:
        row = cv.propose(session, actor, KIND, str(ref["key"]), {"format": FORMAT, "record": "consumed",
                         "validation": body}, base_version=int(ref["approval_version"]),
                         note="validation approval consumed by the claim")  # fmt: skip
    except cv.VersionError as error:
        if error.code == "version_conflict":
            raise AuthorizationRefused(
                "authorization_changed", "the approval changed meanwhile"
            ) from None
        raise
    return {**dict(ref), "consumed_version": row.version}


def consumed_by_claim(session: Session, version: str, reference: Mapping[str, Any] | None) -> bool:
    """True when ``reference`` (a claim's ``authorization``) names an approval that a ``consumed`` record of the same
    document closed for that claim (the post-claim check of every run and verdict)."""
    if not isinstance(reference, Mapping):
        return False
    rows = {r["version"]: r for r in records(session, version)}
    approval = rows.get(reference.get("approval_version"))
    used = rows.get(reference.get("consumed_version"))
    return (
        approval is not None
        and used is not None
        and approval["record"] == "approval"
        and used["record"] == "consumed"
        and used["validation"].get("approval_version") == approval["version"]
        and used["validation"].get("binding_sha256")
        == reference.get("binding_sha256")
        == (approval["validation"].get("binding") or {}).get("binding_sha256")
    )

"""The assistant's settings: one versioned, audited document (``config_versions`` kind ``assistant_settings``).

It never touches the AI accounts, models, profiles or the schedule of the Intraday agents. The validator is the rule: it runs when a
version is saved, applied and rolled back, so no way of writing the document can go around it.
"""

from __future__ import annotations

from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.orm import Session

from maq_api.assistant import connection
from maq_api.services import config_versions as cv

KIND: Final = "assistant_settings"
KEY: Final = "global"

OFF, APPROVAL, ALLOWED, BLOCKED = "off", "approval", "allowed", "blocked"
#: the choices per permission. "allowed" exists only where nothing is run or changed.
CHOICES: Final[dict[str, tuple[str, ...]]] = {
    "system": (OFF, ALLOWED),
    "trading": (OFF, ALLOWED),
    "record": (OFF, ALLOWED),
    "drafts": (OFF, ALLOWED),
    "recommendations": (OFF, ALLOWED),
    "research": (OFF, APPROVAL),
    "paper": (OFF, APPROVAL),
}
#: a profile only fills in these values; the server reads the values, never the name of a profile
PROFILES: Final[dict[str, dict[str, str]]] = {
    "observer": {"system": ALLOWED, "trading": ALLOWED, "record": ALLOWED, "drafts": OFF, "recommendations": ALLOWED,
                 "research": OFF, "paper": OFF},
    "research": {"system": ALLOWED, "trading": ALLOWED, "record": ALLOWED, "drafts": ALLOWED, "recommendations": ALLOWED,
                 "research": APPROVAL, "paper": OFF},
    "operator": {"system": ALLOWED, "trading": ALLOWED, "record": ALLOWED, "drafts": ALLOWED, "recommendations": ALLOWED,
                 "research": APPROVAL, "paper": APPROVAL},
}  # fmt: skip
MAX_QUOTA: Final = 50  # the form's range; the budgets, the queue and the statistical rules hold whatever is chosen
#: tool calls of one answer. The operator chooses inside this range; the time limit, the messages an hour and every rule of a tool stay
CALLS: Final = (20, 80)
KEPT_CALLS: Final = (0, 10)
CONCURRENT_JOBS: Final = (1, 2)
JOB_TIMEOUTS: Final = (None,)  # the sandbox limit of the research worker, as it is: a job has no second limit to offer
RETENTION_DAYS: Final = (7, 30, 90, 365)
REASONING: Final = ("low", "medium", "high", "xhigh")
LANGUAGES: Final = ("dashboard", "en", "sq")
CONTEXT_SCOPES: Final = ("page_and_modules", "none")  # none = the open page is not named to the model


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Permissions(_Model):
    """``system`` and ``trading`` and ``record`` read (services; PAPER results; studies, strategies and lessons)."""

    system: Literal["off", "allowed"] = "allowed"
    trading: Literal["off", "allowed"] = "allowed"
    record: Literal["off", "allowed"] = "allowed"
    drafts: Literal["off", "allowed"] = "allowed"
    recommendations: Literal["off", "allowed"] = "allowed"
    research: Literal["off", "approval"] = "approval"
    paper: Literal["off", "approval"] = "approval"

    @model_validator(mode="before")
    @classmethod
    def _one_switch_before(cls, data: Any) -> Any:
        """A document saved before the modules had one reading switch: what it closed stays closed."""
        if not isinstance(data, dict) or "monitoring" not in data:
            return data
        reads = data["monitoring"]
        return {"system": reads, "trading": reads, "record": reads, "recommendations": data.get("drafts", OFF),
                **{k: v for k, v in data.items() if k != "monitoring"}}  # fmt: skip


class AssistantSettings(_Model):
    enabled: bool = False
    connection_method: Literal["claude_code_subscription", "mcp_client", "anthropic_api"] = "claude_code_subscription"
    model: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._\-\[\]]*$")
    reasoning: Literal["low", "medium", "high", "xhigh"] = "high"
    language: Literal["dashboard", "en", "sq"] = "dashboard"
    context_scope: Literal["page_and_modules", "none"] = "page_and_modules"
    api_fallback: bool = False
    permissions: Permissions = Permissions()
    max_concurrent_jobs: Literal[1, 2] = 1
    #: chosen by the operator; counted from the record, so deleting a draft or a chat gives nothing back
    drafts_per_day: int = Field(default=5, ge=0, le=MAX_QUOTA)
    tests_per_week: int = Field(default=5, ge=0, le=MAX_QUOTA)
    #: ``kept_calls`` of them can only store a recommendation or a review: reading never uses them up
    calls_per_answer: int = Field(default=40, ge=CALLS[0], le=CALLS[1])
    kept_calls: int = Field(default=6, ge=KEPT_CALLS[0], le=KEPT_CALLS[1])
    job_timeout_minutes: None = None
    retention_days: Literal[7, 30, 90, 365] = 90


def _validate(content: dict[str, Any], _: Session) -> dict[str, Any]:
    try:
        parsed = AssistantSettings.model_validate(content)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(x) for x in first["loc"]) or None
        raise cv.VersionError(422, "invalid_settings", f"{where or 'settings'}: {first['msg']}", where) from None
    if (parsed.api_fallback or parsed.connection_method == "anthropic_api") and not connection.API_BILLING_RELEASED:
        raise cv.VersionError(422, "api_billing_not_released",
                              "paid API use is locked in code: it needs a separate decision of the operator",
                              "api_fallback" if parsed.api_fallback else "connection_method")  # fmt: skip
    if parsed.connection_method == "mcp_client":
        raise cv.VersionError(422, "method_not_available", "no client of this kind is installed on the server", "connection_method")
    if parsed.enabled and not connection.CONNECTION_RELEASED:
        raise cv.VersionError(409, "connection_not_verified",
                              "the chat can be switched on only with a released and verified connection", "enabled")  # fmt: skip
    # a release before these two settings refuses the whole document for a field it does not know: at their defaults they stay out of it
    usual = {k for k in ("calls_per_answer", "kept_calls") if getattr(parsed, k) == AssistantSettings.model_fields[k].default}
    return parsed.model_dump(exclude=usual)


cv.register(cv.KindSpec(KIND, mode="single", validate=_validate, label="AI Assistant"))


def stored(db: Session) -> tuple[AssistantSettings, int]:
    """(settings, version of the document); defaults with version 0 before the first save. A document that today's rules refuse
    (or that cannot be read) switches everything off: it never opens a permission the operator had closed."""
    content = cv.active_content(db, KIND, KEY)
    version = cv.latest_version(db, KIND, KEY)
    if content is None:
        return AssistantSettings(), version
    try:
        return AssistantSettings.model_validate(_validate(dict(content), db)), version
    except cv.VersionError:
        return AssistantSettings(permissions=closed()), version


def closed() -> Permissions:
    return Permissions(system="off", trading="off", record="off", drafts="off", recommendations="off", research="off", paper="off")


def profile(permissions: Permissions) -> str:
    return next((name for name, values in PROFILES.items() if values == permissions.model_dump()), "custom")


def save(db: Session, actor: str, content: dict[str, Any], base_version: int) -> int:
    row = cv.propose(db, actor, KIND, KEY, content, base_version=base_version, note="AI Assistant settings")
    cv.activate(db, actor, KIND, KEY, row.version)
    return row.version


def options() -> dict[str, Any]:
    return {
        "connection_method": list(connection.METHODS),
        "connection_method_locked": {"mcp_client": "method_not_available",
                                     **({} if connection.API_BILLING_RELEASED else {"anthropic_api": "api_billing_not_released"})},
        "model": [], "reasoning": list(REASONING), "language": list(LANGUAGES), "context_scope": list(CONTEXT_SCOPES),
        "permissions": {k: list(v) for k, v in CHOICES.items()}, "max_concurrent_jobs": list(CONCURRENT_JOBS),
        "job_timeout_minutes": list(JOB_TIMEOUTS), "retention_days": list(RETENTION_DAYS), "profiles": PROFILES,
        "drafts_per_day": {"min": 0, "max": MAX_QUOTA}, "tests_per_week": {"min": 0, "max": MAX_QUOTA},
        "calls_per_answer": {"min": CALLS[0], "max": CALLS[1]}, "kept_calls": {"min": KEPT_CALLS[0], "max": KEPT_CALLS[1]},
    }  # fmt: skip

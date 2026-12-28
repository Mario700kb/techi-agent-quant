"""The assistant's settings: one versioned, audited document (``config_versions`` kind ``assistant_settings``).

It never touches the AI accounts, models, profiles or the schedule of the Intraday agents. The validator is the rule: it runs when a
version is saved, applied and rolled back, so no way of writing the document can go around it.
"""

from __future__ import annotations

from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from maq_api.assistant import connection
from maq_api.services import config_versions as cv

KIND: Final = "assistant_settings"
KEY: Final = "global"

OFF, APPROVAL, ALLOWED, BLOCKED = "off", "approval", "allowed", "blocked"
#: the choices per permission. "allowed" exists only where nothing is run or changed.
CHOICES: Final[dict[str, tuple[str, ...]]] = {
    "monitoring": (OFF, ALLOWED),
    "drafts": (OFF, ALLOWED),
    "research": (OFF, APPROVAL),
    "paper": (OFF, APPROVAL),
}
CONCURRENT_JOBS: Final = (1, 2)
JOB_TIMEOUTS: Final = (None,)  # the sandbox limit of the research worker, as it is: a job has no second limit to offer
RETENTION_DAYS: Final = (7, 30, 90, 365)
REASONING: Final = ("low", "medium", "high", "xhigh")
LANGUAGES: Final = ("dashboard", "en", "sq")
CONTEXT_SCOPES: Final = ("page_and_modules", "none")  # none = the open page is not named to the model


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Permissions(_Model):
    monitoring: Literal["off", "allowed"] = "allowed"
    drafts: Literal["off", "allowed"] = "allowed"
    research: Literal["off", "approval"] = "approval"
    paper: Literal["off", "approval"] = "approval"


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
    return parsed.model_dump()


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
        return AssistantSettings(permissions=Permissions(monitoring="off", drafts="off", research="off", paper="off")), version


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
        "job_timeout_minutes": list(JOB_TIMEOUTS), "retention_days": list(RETENTION_DAYS),
    }  # fmt: skip

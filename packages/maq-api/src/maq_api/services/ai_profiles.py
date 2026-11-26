"""AI / trading profiles and versioned prompts for LIVE analysis (v03.5.0).

Three document kinds (``services.config_versions``):

* ``ai_prompt`` (library): immutable prompt texts, referenced as ``{key, version}``. The shipped
  analysis system prompt (``agents/prompts/system_prompt.md``, as ``prompt_loader`` returns it) is
  imported as ``analysis-system`` v1, byte for byte. A release that ships a different text adds a
  new imported version at start-up; stored versions never change.
* ``ai_profile`` (library): Scalping / Intraday / Swing / Custom bundles: per agent slot
  (gpt / claude / gemini / deepseek) the activation, role, model (``account_default`` or an
  AI-model registry key) and prompt (``builtin`` or a stored version); Fusion overrides (weights,
  quorum, decision thresholds, regime agreement); scheduler references and the context
  expiration (read by the scheduler; this module does not schedule anything).
* ``ai_profile_selection`` (single, key ``live``): WHICH profile version the live analysis uses.
  Activating a profile is a new selection version: explicit (``confirm``), reauth'd by the route,
  audited, and rolled back like any single document.

Default = today: the start-up import writes the "Current (imported)" profile (every slot on,
``account_default`` model, ``builtin`` prompt, no Fusion override) and selects it. Without any
selection the same profile is used from code (``IMPORTED``). Either way the analysis requests
and the Fusion configuration are exactly the current ones.

Not editable through a profile (no field exists; unknown keys are refused): the execution locks
(``maq_core.safety``), the qualification/approval policy, the risk configuration and its hard
limits (``maq_core.config.limits``), the paid gates (server ceiling, panel switch, confirmation)
and the daily call limits. Fusion overrides are bounded so a profile can never go below the
operator decisions: at least 2 agreeing agents, a regime agreement ratio of at least 0.66.

Interface for the scheduler and other services (read only)::

    from maq_api.services import ai_profiles
    live = ai_profiles.live(session)          # LiveProfile, never None
    live.key, live.version, live.name, live.style
    live.enabled_agents()                     # ["gpt", "claude", ...] switched on in the profile
    live.scheduler                            # {"schedule_profile": "mt5" | None, "mode": str | None,
                                              #  "settings": {name: scalar}}  (opaque references)
    live.context_expiration_minutes           # int | None (None = the caller's default)
    live.fusion_patch                         # dict merged onto fusion_config.yaml, or None
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.orm import Session

from maq_api.services import ai_registry
from maq_api.services import config_versions as cv

PROMPT_KIND, PROFILE_KIND, SELECTION_KIND = "ai_prompt", "ai_profile", "ai_profile_selection"
SELECTION_KEY = "live"
IMPORTED_KEY = "current-imported"
SYSTEM_PROMPT_KEY = "analysis-system"
SLOTS: tuple[str, ...] = ("gpt", "claude", "gemini", "deepseek")
QUORUM_FLOOR = 2  # operator decision 2026-11-18
REGIME_RATIO_FLOOR = 0.66  # operator decision 2026-11-19
MAX_PROMPT_CHARS = 64_000
DocKey = Annotated[str, Field(pattern=cv.KEY_PATTERN.pattern)]
Slot = Literal["gpt", "claude", "gemini", "deepseek"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- prompts
class Prompt(_Model):
    format: Literal["techi-ai-prompt/1"] = "techi-ai-prompt/1"
    purpose: Literal["analysis_system"] = "analysis_system"
    text: Annotated[str, Field(min_length=1, max_length=MAX_PROMPT_CHARS)]
    origin: Annotated[str, Field(max_length=200)] = "operator"

    @model_validator(mode="after")
    def _printable(self) -> Prompt:
        if "\x00" in self.text:
            raise ValueError("the prompt text holds a NUL character")
        return self


class PromptRef(_Model):
    key: DocKey
    version: Annotated[int, Field(ge=1)]


# --------------------------------------------------------------------------- profiles
class SlotSettings(_Model):
    enabled: bool = True
    role: Literal["research_analyst"] = "research_analyst"
    model: Literal["account_default"] | DocKey = "account_default"
    prompt: Literal["builtin"] | PromptRef = "builtin"


class Thresholds(_Model):
    strong_buy: Annotated[float, Field(ge=0.25, le=1.0)]
    buy: Annotated[float, Field(ge=0.25, le=0.95)]
    sell: Annotated[float, Field(ge=-0.95, le=-0.25)]
    strong_sell: Annotated[float, Field(ge=-1.0, le=-0.25)]

    @model_validator(mode="after")
    def _ordering(self) -> Thresholds:
        if not (self.strong_sell <= self.sell < 0 < self.buy <= self.strong_buy):
            raise ValueError("thresholds must satisfy strong_sell <= sell < 0 < buy <= strong_buy")
        return self


class FusionOverrides(_Model):
    weights: dict[Slot, Annotated[float, Field(ge=0.0, le=1.0)]] | None = None
    min_agreeing_agents: Annotated[int, Field(ge=QUORUM_FLOOR, le=4)] | None = None
    thresholds: Thresholds | None = None
    regime_min_agreement_ratio: Annotated[float, Field(ge=REGIME_RATIO_FLOOR, le=1.0)] | None = None

    @model_validator(mode="after")
    def _weights(self) -> FusionOverrides:
        if self.weights is not None and sum(self.weights.values()) <= 0:
            raise ValueError("at least one weight must be above 0")
        return self

    def patch(self) -> dict[str, Any]:
        """The overrides in ``fusion_config.yaml`` shape (merged onto the shared file)."""
        out: dict[str, Any] = {}
        if self.weights is not None:
            out.setdefault("voting", {})["default_weights"] = dict(self.weights)
        if self.thresholds is not None:
            out.setdefault("voting", {})["thresholds"] = self.thresholds.model_dump()
        if self.min_agreeing_agents is not None:
            out["quorum"] = {"min_agreeing_agents": self.min_agreeing_agents}
        if self.regime_min_agreement_ratio is not None:
            out["regime_agreement"] = {"min_agreement_ratio": self.regime_min_agreement_ratio}
        return out


Scalar = str | int | float | bool | None


class SchedulerRefs(_Model):
    schedule_profile: Literal["mt5", "binance_spot"] | None = None
    mode: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")] | None = None
    settings: dict[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")], Scalar] = Field(
        default_factory=dict, max_length=20
    )


class ContextSettings(_Model):
    expiration_minutes: Annotated[int, Field(ge=1, le=1440)] | None = None


class Profile(_Model):
    format: Literal["techi-ai-profile/1"] = "techi-ai-profile/1"
    name: Annotated[str, Field(min_length=1, max_length=64)]
    style: Literal["imported", "scalping", "intraday", "swing", "custom"]
    description: Annotated[str, Field(max_length=500)] = ""
    slots: dict[Slot, SlotSettings]
    fusion: FusionOverrides | None = None  # None = fusion_config.yaml as it is
    scheduler: SchedulerRefs = Field(default_factory=SchedulerRefs)
    context: ContextSettings = Field(default_factory=ContextSettings)

    @model_validator(mode="after")
    def _slots(self) -> Profile:
        if set(self.slots) != set(SLOTS):
            raise ValueError(f"slots must list exactly {', '.join(SLOTS)}")
        if not any(s.enabled for s in self.slots.values()):
            raise ValueError("at least one agent slot must be switched on")
        return self


class Selection(_Model):
    format: Literal["techi-ai-profile-selection/1"] = "techi-ai-profile-selection/1"
    profile: DocKey
    version: Annotated[int, Field(ge=1)]


IMPORTED: dict[str, Any] = Profile(
    name="Current (imported)", style="imported",
    description="Production behaviour as it was before profiles: every agent on, the AI account's "
                "model, the shipped system prompt, fusion_config.yaml unchanged.",
    slots={s: SlotSettings() for s in SLOTS},
).model_dump(mode="json")  # fmt: skip


def _parse(model: type[_Model], content: dict[str, Any], code: str) -> Any:
    try:
        return model.model_validate(content)
    except ValidationError as error:
        message, loc = ai_registry._error_text(error)
        raise cv.VersionError(422, code, message, loc) from None


def _check_references(session: Session, profile: Profile, *, live: bool) -> None:
    """Every model key names a registry entry for that slot; every prompt version exists.
    ``live`` (activation): the selected entries must also be enabled."""
    table = ai_registry.entries(session)
    for slot, settings in profile.slots.items():
        if settings.model != "account_default":
            entry = table.get(settings.model)
            if entry is None:
                raise cv.VersionError(422, "unknown_model", f"{slot}: no registry entry {settings.model}",
                                      f"slots.{slot}.model")  # fmt: skip
            if entry.provider != slot or f"analysis:{slot}" not in entry.roles:
                raise cv.VersionError(422, "model_role", f"{slot}: {settings.model} does not have the "
                                      f"analysis:{slot} role", f"slots.{slot}.model")  # fmt: skip
            if live and settings.enabled and not entry.enabled:
                raise cv.VersionError(409, "model_disabled", f"{slot}: {settings.model} is disabled",
                                      f"slots.{slot}.model")  # fmt: skip
        if isinstance(settings.prompt, PromptRef):
            row = cv.get_version(session, PROMPT_KIND, settings.prompt.key, settings.prompt.version)
            if row.status != "published":
                raise cv.VersionError(
                    422, "prompt_unavailable", f"{slot}: prompt version is {row.status}"
                )


def _validate_prompt(content: dict[str, Any], session: Session) -> dict[str, Any]:
    return _parse(Prompt, content, "invalid_prompt").model_dump(mode="json")  # type: ignore[no-any-return]


def _validate_profile(content: dict[str, Any], session: Session) -> dict[str, Any]:
    profile: Profile = _parse(Profile, content, "invalid_profile")
    _check_references(session, profile, live=False)
    return profile.model_dump(mode="json")


def _validate_selection(content: dict[str, Any], session: Session) -> dict[str, Any]:
    selection: Selection = _parse(Selection, content, "invalid_selection")
    row = cv.get_version(session, PROFILE_KIND, selection.profile, selection.version)
    _check_references(session, Profile.model_validate(row.content), live=True)
    return selection.model_dump(mode="json")


cv.register(cv.KindSpec(PROMPT_KIND, mode="library", validate=_validate_prompt, label="AI prompts"))
cv.register(
    cv.KindSpec(PROFILE_KIND, mode="library", validate=_validate_profile, label="AI profiles")
)
cv.register(cv.KindSpec(SELECTION_KIND, mode="single", validate=_validate_selection,
                        label="Live AI profile"))  # fmt: skip


# --------------------------------------------------------------------------- live resolution
@dataclass(frozen=True)
class SlotPlan:
    agent: str
    enabled: bool
    role: str
    model_ref: str  # "account_default" or a registry key
    entry: ai_registry.ModelEntry | None  # the selected entry (None for account_default)
    prompt_ref: dict[str, Any] | None  # None = builtin
    system_prompt: str | None  # None = the shipped prompt (prompt_loader)
    problem: str | None = None  # why this slot cannot run (missing reference)

    @property
    def model(self) -> str | None:
        """The model to call, or None = the AI account's model (today's behaviour)."""
        return self.entry.model_id if self.entry is not None else None

    @property
    def timeout_seconds(self) -> int | None:
        return self.entry.request.timeout_seconds if self.entry is not None else None


@dataclass(frozen=True)
class LiveProfile:
    key: str
    version: int | None  # None: the built-in default (nothing imported yet)
    name: str
    style: str
    sha256: str
    selection_version: int | None
    slots: dict[str, SlotPlan]
    fusion_patch: dict[str, Any] | None
    scheduler: dict[str, Any] = field(default_factory=dict)
    context_expiration_minutes: int | None = None

    def enabled_agents(self) -> list[str]:
        return [s for s, plan in self.slots.items() if plan.enabled]

    @property
    def is_default(self) -> bool:
        """Byte-identical to the pre-profile behaviour (no model, prompt or Fusion change)."""
        return self.fusion_patch is None and all(
            p.enabled and p.entry is None and p.system_prompt is None for p in self.slots.values()
        )

    def system_prompts(self) -> dict[str, str]:
        return {s: p.system_prompt for s, p in self.slots.items() if p.system_prompt is not None}

    def provenance(self) -> dict[str, Any]:
        return {
            "key": self.key, "version": self.version, "name": self.name, "style": self.style,
            "sha256": self.sha256, "selection_version": self.selection_version,
            # "prompt_ref", not "prompt": run provenance is redacted and drops "prompt" keys
            "slots": {s: {"enabled": p.enabled, "model": p.model_ref, "prompt_ref": p.prompt_ref}
                      for s, p in self.slots.items()},
            "fusion_patch": self.fusion_patch,
        }  # fmt: skip


def resolve(session: Session, key: str, version: int | None, content: dict[str, Any],
            selection_version: int | None = None) -> LiveProfile:  # fmt: skip
    profile = Profile.model_validate(content)
    table = ai_registry.entries(session)
    slots: dict[str, SlotPlan] = {}
    for slot in SLOTS:
        settings = profile.slots[slot]  # type: ignore[index]
        entry, problem, text, ref = None, None, None, None
        if settings.model != "account_default":
            entry = table.get(settings.model)
            if entry is None:
                problem = (
                    f"the active AI profile selects {settings.model}, which is not in AI Models"
                )
        if isinstance(settings.prompt, PromptRef):
            ref = settings.prompt.model_dump()
            try:
                row = cv.get_version(
                    session, PROMPT_KIND, settings.prompt.key, settings.prompt.version
                )
                text = str(row.content["text"])
            except cv.VersionError:
                problem = f"prompt {settings.prompt.key} v{settings.prompt.version} does not exist"
        slots[slot] = SlotPlan(slot, settings.enabled, settings.role, settings.model, entry, ref, text,
                               problem)  # fmt: skip
    patch = profile.fusion.patch() if profile.fusion is not None else None
    return LiveProfile(key=key, version=version, name=profile.name, style=profile.style,
                       sha256=cv.sha256(profile.model_dump(mode="json")),
                       selection_version=selection_version, slots=slots, fusion_patch=patch or None,
                       scheduler=profile.scheduler.model_dump(mode="json"),
                       context_expiration_minutes=profile.context.expiration_minutes)  # fmt: skip


def live(session: Session) -> LiveProfile:
    """The profile the live analysis uses now (the imported default when none is selected)."""
    row = cv.active(session, SELECTION_KIND, SELECTION_KEY)
    if row is None:
        return resolve(session, IMPORTED_KEY, None, IMPORTED)
    selection = Selection.model_validate(row.content)
    profile = cv.get_version(session, PROFILE_KIND, selection.profile, selection.version)
    return resolve(
        session, selection.profile, selection.version, dict(profile.content), row.version
    )


def slot_refusal(session: Session, plan: SlotPlan, profile: LiveProfile, *,
                 account_model: str | None, has_account: bool) -> str | None:  # fmt: skip
    """Why the live profile does not let ``plan.agent`` run, or None."""
    if not plan.enabled:
        return f"switched off in the active AI profile '{profile.name}'"
    if plan.problem:
        return plan.problem
    if plan.entry is not None:
        if not has_account:
            return (f"the active AI profile selects {plan.entry.model_id}: that needs an enabled "
                    f"{plan.agent} AI account (Settings → AI Providers)")  # fmt: skip
        if not plan.entry.enabled:
            return f"{plan.entry.model_id} is disabled in AI Models"
        return None
    found = ai_registry.entry_for(session, plan.agent, account_model) if has_account else None
    if found is not None and not found[1].enabled:
        return f"{found[1].model_id} is disabled in AI Models"
    return None


def merged_fusion(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """``base`` (fusion_config.yaml as read) with the profile's overrides, validated with the shared
    schema (an invalid merge raises: the run records a fusion error, never a decision)."""
    from maq_core.config.loader import deep_merge
    from maq_core.config.models import FusionConfig

    merged = deep_merge(base, patch)
    FusionConfig.model_validate(merged)
    return merged


# --------------------------------------------------------------------------- views / writes
def profile_view(row: Any) -> dict[str, Any]:
    return {**cv.view(row, with_content=False), "content": row.content}


def overview(session: Session) -> dict[str, Any]:
    current = live(session)
    selection = cv.active(session, SELECTION_KIND, SELECTION_KEY)
    profiles = []
    for doc in cv.documents(session, PROFILE_KIND):
        latest = cv.get_version(session, PROFILE_KIND, doc["key"], doc["latest_version"])
        profiles.append({**doc, "latest": profile_view(latest),
                         "live_version": current.version if current.key == doc["key"] else None})  # fmt: skip
    prompts = []
    for doc in cv.documents(session, PROMPT_KIND):
        rows = [
            cv.get_version(session, PROMPT_KIND, doc["key"], v)
            for v in range(1, doc["latest_version"] + 1)
        ]
        prompts.append({**doc, "versions_list": [
            {**cv.view(r, with_content=False), "origin": r.content.get("origin"),
             "chars": len(str(r.content.get("text", ""))), "text": r.content.get("text")} for r in rows]})  # fmt: skip
    return {
        "live": {**current.provenance(), "is_default": current.is_default,
                 "scheduler": current.scheduler,
                 "context_expiration_minutes": current.context_expiration_minutes},
        "selection": cv.view(selection) if selection is not None else None,
        "profiles": profiles,
        "prompts": prompts,
        "slots": list(SLOTS),
        "floors": {"min_agreeing_agents": QUORUM_FLOOR, "regime_min_agreement_ratio": REGIME_RATIO_FLOOR},
        "not_editable": ["execution locks", "qualification policy", "risk limits (limits.py)",
                         "paid gates", "daily call limits"],
    }  # fmt: skip


def save_profile(session: Session, actor: str, key: str, content: dict[str, Any], *,
                 base_version: int | None = None, note: str | None = None) -> Any:  # fmt: skip
    if key == IMPORTED_KEY and content.get("style") != "imported":
        raise cv.VersionError(
            422, "imported_style", "the imported profile keeps the style 'imported'"
        )
    if key != IMPORTED_KEY and content.get("style") == "imported":
        raise cv.VersionError(
            422, "imported_style", "only the imported profile has the style 'imported'"
        )
    return cv.propose(
        session, actor, PROFILE_KIND, key, content, base_version=base_version, note=note
    )


def save_prompt(session: Session, actor: str, key: str, text: str, *, base_version: int | None = None,
                note: str | None = None) -> Any:  # fmt: skip
    return cv.propose(session, actor, PROMPT_KIND, key, {"text": text, "origin": "operator"},
                      base_version=base_version, note=note)  # fmt: skip


def activate_profile(session: Session, actor: str, key: str, version: int, *, confirm: bool,
                     note: str | None = None) -> Any:  # fmt: skip
    """Make ``key`` v``version`` the live profile (an explicit, versioned, audited change)."""
    if confirm is not True:
        raise cv.VersionError(422, "confirmation_required",
                              "activating a profile changes the live analysis: confirm it", "confirm")  # fmt: skip
    current = cv.active_content(session, SELECTION_KIND, SELECTION_KEY)
    if current == {"format": "techi-ai-profile-selection/1", "profile": key, "version": version}:
        raise cv.VersionError(409, "unchanged", f"{key} v{version} is already the live profile")
    row = cv.propose(session, actor, SELECTION_KIND, SELECTION_KEY,
                     {"profile": key, "version": version}, note=note or f"activate {key} v{version}")  # fmt: skip
    return cv.activate(session, actor, SELECTION_KIND, SELECTION_KEY, row.version)


# --------------------------------------------------------------------------- start-up import
def shipped_prompt(root: str | Path) -> str:
    from maq_api.services.analysis import legacy

    return str(legacy("agents.prompt_loader", str(root)).load_system_prompt())


def import_current(session: Session, root: str | Path) -> list[Any]:
    """The shipped prompt as a version (when no version holds its exact text), and, once, the
    "Current (imported)" profile and its selection. Returns the new versions."""
    rows: list[Any] = []
    text = shipped_prompt(root)
    digest = hashlib.sha256(text.encode()).hexdigest()
    existing = cv.latest_version(session, PROMPT_KIND, SYSTEM_PROMPT_KEY)
    known = {hashlib.sha256(str(cv.get_version(session, PROMPT_KIND, SYSTEM_PROMPT_KEY, v).content["text"])
                            .encode()).hexdigest() for v in range(1, existing + 1)}  # fmt: skip
    if digest not in known:
        rows.append(cv.propose(session, None, PROMPT_KIND, SYSTEM_PROMPT_KEY,
                               {"text": text, "origin": "imported: agents/prompts/system_prompt.md"},
                               note="shipped system prompt imported unchanged", system=True))  # fmt: skip
    if not cv.latest_version(session, PROFILE_KIND, IMPORTED_KEY):
        rows.append(cv.propose(session, None, PROFILE_KIND, IMPORTED_KEY, IMPORTED,
                               note="production behaviour imported", system=True))  # fmt: skip
    if not cv.latest_version(session, SELECTION_KIND, SELECTION_KEY):
        selection = cv.propose(session, None, SELECTION_KIND, SELECTION_KEY,
                               {"profile": IMPORTED_KEY, "version": 1},
                               note="the imported profile is live", system=True)  # fmt: skip
        rows.append(
            cv.activate(
                session, None, SELECTION_KIND, SELECTION_KEY, selection.version, system=True
            )
        )
    return rows


def import_all(session: Session, root: str | Path) -> int:
    """Start-up import of the registry, the prompt and the profile (idempotent; one audit entry)."""
    rows = ai_registry.import_current(session) + import_current(session, root)
    cv.record_import(session, rows, "start-up import of the current AI configuration")
    return len(rows)

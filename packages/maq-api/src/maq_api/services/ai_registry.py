"""The AI model registry for LIVE analysis (v03.5.0; documents of kind ``ai_model``).

Each entry is a versioned document (``services.config_versions``, mode ``single``): provider (one
of the existing adapters), model id, display name, capabilities, request settings, pricing,
USD budgets, enabled flag and roles. An edit is a new version; history, diff and rollback come
from the versioning service. Keys and secrets never live here: the provider key stays in the
AI account's credential (``services.ai_accounts``, encrypted, write-only).

What an entry changes in production, and what it does NOT:

* **Model and timeout of a slot** only when the live AI profile selects the entry for that slot
  (``services.ai_profiles``). The imported profile selects ``account_default`` everywhere: the
  model and timeout of the enabled AI account, exactly as before.
* **Price**: an entry's price is a layer of ``ai_costs.prices`` (default table < registry entry
  < operator override in Settings). The imported entries copy the default table, so every cost
  estimate is unchanged. An unknown price is never guessed: a model without one stays unpriced,
  and a model with a USD budget but no price is REFUSED (no budget math on an unknown price).
* **Budgets** (``daily_usd`` / ``monthly_usd``, UTC day / calendar month): checked with the daily
  call limits before a paid run (``AnalysisService.usage_limits``); the spend is the sum of the
  cost estimates of real calls of that provider slot and model (``model_id`` or ``aliases``). A
  call with tokens but no estimate makes the budget uncheckable: refused. The budget is checked
  before a run, so one run can overshoot it by at most its own calls. Call limits (e.g. 48 a day)
  are unchanged and still apply.
* **Enabled**: a disabled entry blocks every slot that would use its model (also through
  ``account_default``).
* **Retries** (``request.max_retries``, 0..2, default 0): RECORDED ONLY. The live pipeline keeps
  the "one call per agent, no retries" rule (CLAUDE.md, ADR-0018): every client is built with
  ``max_retries=0`` whatever the entry says. Applying a non-zero value needs a reviewed ADR
  amendment; the UI says so.
* **Capabilities** (structured output, effort levels, thinking mode, max input/output tokens) are
  descriptive: the live request bodies do not change with them (no effort, no thinking block is
  sent by the analysis adapters).

Research (Strategy Factory generator): the generator keeps using the REVIEWED file
``factory/research_models.yaml`` (pre-registered campaigns copy their profile and are never
changed). ``research_options`` lists entries marked ``research_capable`` with the
``research_generator`` role and a verified price, and says whether the reviewed file already
holds a matching ``verified`` entry (``preregistrable``). ``research_entry_yaml`` exports an entry
as a ``status: unverified`` research entry for a reviewer to check and commit: promoting is a
reviewed code change, never a database write.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AgentOutput, AiAccount, AnalysisRun
from maq_api.services import config_versions as cv
from maq_api.services import providers

KIND = "ai_model"
FORMAT = "techi-ai-model/1"
MODEL_ID = r"^[A-Za-z0-9._:/-]{1,64}$"
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
THINKING_MODES = ("unknown", "none", "optional", "adaptive_always_on", "budget")
ROLES = (*(f"analysis:{p}" for p in providers.PROVIDER_IDS), "research_generator")
MAX_RETRIES_BOUND = 2
MAX_BUDGET_USD = 10_000.0
Price = Annotated[float, Field(ge=0, le=1000)]  # USD per million tokens
Effort = Literal["minimal", "low", "medium", "high", "xhigh", "max"]
Role = Literal["analysis:gpt", "analysis:claude", "analysis:gemini", "analysis:deepseek",
               "analysis:nvidia", "research_generator"]  # fmt: skip
Provider = Literal["claude", "gpt", "gemini", "deepseek", "nvidia"]
RETRY_NOTE = ("recorded only: the live analysis keeps one call per agent with no retries "
              "(max_retries=0); a non-zero value needs a reviewed ADR amendment")  # fmt: skip


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Capabilities(_Model):
    structured_output: bool | None = None  # None = unknown
    reasoning_effort_levels: tuple[Effort, ...] = ()
    thinking_mode: Literal["unknown", "none", "optional", "adaptive_always_on", "budget"] = (
        "unknown"
    )
    max_input_tokens: Annotated[int, Field(ge=1000, le=100_000_000)] | None = None
    max_output_tokens: Annotated[int, Field(ge=1, le=10_000_000)] | None = None

    @model_validator(mode="after")
    def _unique_levels(self) -> Capabilities:
        if len(set(self.reasoning_effort_levels)) != len(self.reasoning_effort_levels):
            raise ValueError("reasoning_effort_levels lists a level twice")
        return self


class RequestSettings(_Model):
    timeout_seconds: Annotated[int, Field(ge=5, le=900)] | None = None  # None = the account's
    max_retries: Annotated[int, Field(ge=0, le=MAX_RETRIES_BOUND)] = 0  # recorded only


class Pricing(_Model):
    currency: Literal["USD"] = "USD"
    input_per_mtok: Price
    output_per_mtok: Price
    cache_read_per_mtok: Price | None = None
    cache_write_per_mtok: Price | None = None
    source: Annotated[str, Field(max_length=255)] | None = None
    verified_on: date | None = None
    verified: bool = False

    @model_validator(mode="after")
    def _verified_needs_source(self) -> Pricing:
        if self.verified and (not self.source or not self.source.startswith("https://")
                              or self.verified_on is None):  # fmt: skip
            raise ValueError("a verified price needs an https source and a verification date")
        return self


class Budgets(_Model):
    daily_usd: Annotated[float, Field(gt=0, le=MAX_BUDGET_USD)] | None = None
    monthly_usd: Annotated[float, Field(gt=0, le=MAX_BUDGET_USD)] | None = None

    @model_validator(mode="after")
    def _order(self) -> Budgets:
        if (
            self.daily_usd is not None
            and self.monthly_usd is not None
            and self.monthly_usd < self.daily_usd
        ):
            raise ValueError("the monthly budget must not be below the daily budget")
        return self

    @property
    def any(self) -> bool:
        return self.daily_usd is not None or self.monthly_usd is not None


class ModelEntry(_Model):
    format: Literal["techi-ai-model/1"] = "techi-ai-model/1"
    provider: Provider
    model_id: Annotated[str, Field(pattern=MODEL_ID)]
    display_name: Annotated[str, Field(min_length=1, max_length=80)]
    aliases: tuple[Annotated[str, Field(pattern=MODEL_ID)], ...] = Field(default=(), max_length=8)
    enabled: bool = True
    capabilities: Capabilities = Field(default_factory=Capabilities)
    request: RequestSettings = Field(default_factory=RequestSettings)
    pricing: Pricing | None = None
    budgets: Budgets = Field(default_factory=Budgets)
    roles: tuple[Role, ...] = ()
    research_capable: bool = False
    notes: Annotated[str, Field(max_length=500)] = ""

    @model_validator(mode="after")
    def _rules(self) -> ModelEntry:
        wrong = [
            r for r in self.roles if r.startswith("analysis:") and r != f"analysis:{self.provider}"
        ]
        if wrong:
            raise ValueError(
                f"a {self.provider} model can only fill the analysis:{self.provider} slot"
            )
        if len(set(self.roles)) != len(self.roles):
            raise ValueError("a role is listed twice")
        if "research_generator" in self.roles and not self.research_capable:
            raise ValueError("the research_generator role needs research_capable")
        if self.research_capable and self.provider != "claude":
            raise ValueError(
                "the research generator adapter supports Anthropic (claude) models only"
            )
        if self.budgets.any and self.pricing is None:
            raise ValueError(
                "a USD budget needs a price (an unknown price is never used for budget math)"
            )
        if self.model_id in self.aliases:
            raise ValueError("an alias repeats the model id")
        return self


def entry_key(provider: str, model_id: str) -> str:
    """The document key of (provider, model): ``claude.claude-opus-5-5``, ``deepseek.deepseek-ai_deepseek-v3.2``."""
    slug = re.sub(r"[^a-z0-9._-]", "_", model_id.lower())
    return f"{provider}.{slug}"[:64]


def _error_text(error: ValidationError) -> tuple[str, str | None]:
    first = error.errors()[0]
    loc = ".".join(str(p) for p in first.get("loc", ()))
    return (f"{loc}: {first.get('msg')}" if loc else str(first.get("msg"))), (loc or None)


def parse(content: dict[str, Any]) -> ModelEntry:
    try:
        return ModelEntry.model_validate(content)
    except ValidationError as error:
        message, field = _error_text(error)
        raise cv.VersionError(422, "invalid_model_entry", message, field) from None


def _validate(content: dict[str, Any], session: Session) -> dict[str, Any]:
    return parse(content).model_dump(mode="json")


SPEC = cv.register(cv.KindSpec(KIND, mode="single", validate=_validate, label="AI model registry"))


# --------------------------------------------------------------------------- reads
def entries(session: Session) -> dict[str, ModelEntry]:
    """key -> the active version of every registry entry."""
    return {key: ModelEntry.model_validate(row.content)
            for key, row in cv.active_documents(session, KIND).items()}  # fmt: skip


def entry_for(session: Session, provider: str, model: str | None,
              table: dict[str, ModelEntry] | None = None) -> tuple[str, ModelEntry] | None:  # fmt: skip
    if not model:
        return None
    for key, entry in (table if table is not None else entries(session)).items():
        if entry.provider == provider and (entry.model_id == model or model in entry.aliases):
            return key, entry
    return None


def registry_prices(session: Session) -> dict[str, tuple[float, float]]:
    """model name (id and aliases) -> (input, output) USD per MTok, for ``ai_costs.prices``."""
    out: dict[str, tuple[float, float]] = {}
    for entry in entries(session).values():
        if entry.pricing is None:
            continue
        for name in (entry.model_id, *entry.aliases):
            out[name] = (entry.pricing.input_per_mtok, entry.pricing.output_per_mtok)
    return out


def _day_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def _month_start(now: datetime) -> datetime:
    return _day_start(now).replace(day=1)


def spend(session: Session, entry: ModelEntry, since: datetime) -> tuple[float, int, int]:
    """(estimated USD, calls, calls with tokens but no estimate) of real calls since ``since``."""
    from maq_api.services.ai_costs import REAL

    names = (entry.model_id, *entry.aliases)
    rows = session.execute(
        select(AgentOutput.cost_usd, AgentOutput.tokens_in, AgentOutput.tokens_out)
        .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
        .where(REAL, AgentOutput.agent_id == entry.provider, AgentOutput.model.in_(names),
               AgentOutput.created_at >= since, AgentOutput.status != "unavailable")
    ).all()  # fmt: skip
    usd = sum(float(r.cost_usd) for r in rows if r.cost_usd is not None)
    unpriced = sum(1 for r in rows if r.cost_usd is None
                   and (r.tokens_in is not None or r.tokens_out is not None))  # fmt: skip
    return round(usd, 6), len(rows), unpriced


def budget_state(
    session: Session, entry: ModelEntry, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    out: dict[str, Any] = {}
    for label, limit, since in (("daily", entry.budgets.daily_usd, _day_start(now)),
                                ("monthly", entry.budgets.monthly_usd, _month_start(now))):  # fmt: skip
        usd, calls, unpriced = spend(session, entry, since)
        out[label] = {"limit_usd": limit, "spent_usd": usd, "calls": calls,
                      "unpriced_calls": unpriced,
                      "reached": limit is not None and usd >= limit}  # fmt: skip
    return out


def budget_refusal(session: Session, provider: str, model: str | None,
                   now: datetime | None = None) -> str | None:  # fmt: skip
    """Why a paid call of ``provider``/``model`` must not start (budget), or None."""
    from maq_api.services import ai_costs

    found = entry_for(session, provider, model)
    if found is None:
        return None
    _, entry = found
    if not entry.budgets.any:
        return None
    if entry.model_id not in ai_costs.prices(session):
        return (f"{entry.model_id} has a USD budget but no price: refused (an unknown price is "
                "never used for budget math); add its price in AI Models")  # fmt: skip
    state = budget_state(session, entry, now)
    for label in ("daily", "monthly"):
        item = state[label]
        if item["limit_usd"] is None:
            continue
        if item["unpriced_calls"]:
            return (f"{entry.model_id}: {item['unpriced_calls']} call(s) this {label} period have "
                    "no cost estimate, so the budget cannot be checked: refused")  # fmt: skip
        if item["reached"]:
            period = "today, UTC" if label == "daily" else "this month, UTC"
            return (f"{label} budget reached for {entry.model_id} ({item['spent_usd']:.4f} of "
                    f"{item['limit_usd']:.2f} USD {period}); change it in AI Models")  # fmt: skip
    return None


def view(session: Session, key: str, entry: ModelEntry, row: Any = None,
         accounts: dict[str, AiAccount] | None = None) -> dict[str, Any]:  # fmt: skip
    from maq_api.services import ai_costs

    price = ai_costs.prices(session).get(entry.model_id)
    account = (accounts or {}).get(entry.provider)
    return {
        "key": key,
        **entry.model_dump(mode="json"),
        "version": row.version if row is not None else None,
        "updated_at": row.created_at.isoformat() if row is not None and row.created_at else None,
        "effective_price": None if price is None else {
            "input_per_mtok": price.input_per_mtok, "output_per_mtok": price.output_per_mtok,
            "source": price.source},
        "budget": budget_state(session, entry),
        "account_default": account is not None and account.default_model in (entry.model_id, *entry.aliases),
        "retry_note": RETRY_NOTE if entry.request.max_retries else None,
    }  # fmt: skip


def list_views(session: Session) -> list[dict[str, Any]]:
    from maq_api.services.analysis import AnalysisService

    accounts = AnalysisService.enabled_accounts(session)
    rows = cv.active_documents(session, KIND)
    return [view(session, key, ModelEntry.model_validate(row.content), row, accounts)
            for key, row in sorted(rows.items(), key=lambda kv: (kv[1].content.get("provider"), kv[0]))]  # fmt: skip


# --------------------------------------------------------------------------- writes
def save(session: Session, actor: str, content: dict[str, Any], *, key: str | None = None,
         base_version: int | None = None, apply: bool = True, note: str | None = None) -> Any:  # fmt: skip
    """Create (``key=None``) or change an entry: a new version, applied at once unless ``apply=False``."""
    entry = parse(content)
    derived = entry_key(entry.provider, entry.model_id)
    if key is None:
        if cv.latest_version(session, KIND, derived):
            raise cv.VersionError(
                409, "exists", f"{entry.provider} {entry.model_id} is already in the registry"
            )
    elif key != derived:
        raise cv.VersionError(422, "identity_change", "provider and model id cannot change: add a new entry",
                              "model_id")  # fmt: skip
    else:
        cv.spec(KIND)
        if not cv.latest_version(session, KIND, key):
            raise cv.VersionError(404, "not_found", f"no registry entry {key}")
    row = cv.propose(session, actor, KIND, derived, entry.model_dump(mode="json"),
                     base_version=base_version, note=note)  # fmt: skip
    if apply:
        row = cv.activate(session, actor, KIND, derived, row.version)
    return row


# --------------------------------------------------------------------------- connection test
def free_check(
    entry: ModelEntry, result: providers.TestResult, *, nvidia: bool = False
) -> dict[str, Any]:
    """agent_probe semantics from the provider's model list (no prompt, no tokens).

    ``model_accessible`` is ``yes`` only when the list names the model; NVIDIA's catalogue
    answers without a key, so nothing there is proven (``unverified``)."""
    names = {entry.model_id, *entry.aliases}
    listed = bool(names & set(result.models))
    if result.state == "no":
        accessible = "no"
    elif result.state == "yes" and not nvidia:
        accessible = "yes" if listed else ("no" if result.models else "unverified")
    else:
        accessible = "unverified"
    return {
        "kind": "free",
        "installed": {"state": "yes", "detail": "API adapter (no CLI)"},
        "authenticated": {"state": result.state, "detail": result.detail},
        "reachable": {"state": "yes" if result.latency_ms is not None and result.state != "unverified"
                      else "unverified", "detail": f"{result.latency_ms} ms" if result.latency_ms else ""},
        "model_accessible": {"state": accessible,
                             "detail": "listed by the provider" if listed else "not in the provider's model list"
                             if accessible == "no" else "a free check cannot prove it"},
        "prompt_sent": False,
        "cost_usd": 0.0,
    }  # fmt: skip


# --------------------------------------------------------------------------- research bridge
def research_options(session: Session) -> list[dict[str, Any]]:
    """Registry entries a NEW campaign may offer (research-capable, generator role, verified price).

    ``preregistrable`` is True only when the reviewed ``research_models.yaml`` already holds a
    ``verified`` entry with the same id and the same input/output price: the pre-registration
    still requires that reviewed entry (``research_models.require_verified``)."""
    from maq_api.factory import research_models

    reviewed = research_models.registry()
    out = []
    for key, entry in sorted(entries(session).items()):
        if not (entry.enabled and entry.research_capable and "research_generator" in entry.roles
                and entry.pricing is not None and entry.pricing.verified):  # fmt: skip
            continue
        found = reviewed.get(entry.model_id)
        same_price = (found is not None and found.pricing is not None
                      and found.pricing.input_per_mtok == entry.pricing.input_per_mtok
                      and found.pricing.output_per_mtok == entry.pricing.output_per_mtok)  # fmt: skip
        if found is None:
            state = "needs_review"
        elif found.status != "verified":
            state = f"reviewed_{found.status}"
        else:
            state = "reviewed" if same_price else "price_differs"
        out.append({"key": key, "model_id": entry.model_id, "display_name": entry.display_name,
                    "provider": entry.provider, "pricing": entry.pricing.model_dump(mode="json"),
                    "review_state": state, "preregistrable": state == "reviewed"})  # fmt: skip
    return out


OFFICIAL = re.compile(r"^https://platform\.claude\.com/docs/en/[a-z0-9/_.-]+$")


def research_entry(entry: ModelEntry) -> tuple[dict[str, Any] | None, list[str]]:
    """The entry as a ``techi-research-models/1`` model (``status: unverified``) and the issues
    that block an export. The reviewer checks every value against the official pages."""
    from maq_api.factory import research_models

    issues: list[str] = []
    if entry.provider != "claude" or not entry.research_capable:
        issues.append("only research-capable claude entries can be exported")
    if not re.match(research_models.MODEL_ID, entry.model_id):
        issues.append("the research registry needs a lower-case id (a-z 0-9 -)")
    caps = entry.capabilities
    if caps.thinking_mode != "adaptive_always_on":
        issues.append("the generator adapter supports thinking_mode adaptive_always_on only")
    if caps.structured_output is not True:
        issues.append("the generator needs structured outputs")
    levels = [lv for lv in caps.reasoning_effort_levels if lv in research_models.EFFORT_ORDER]
    if not levels:
        issues.append("reasoning_effort_levels must name the provider's effort levels")
    if caps.max_output_tokens is None or caps.max_input_tokens is None:
        issues.append("max_input_tokens and max_output_tokens are required")
    if entry.pricing is None or not entry.pricing.verified:
        issues.append("a verified price is required")
    if issues:
        return None, issues
    assert entry.pricing is not None and caps.max_output_tokens and caps.max_input_tokens
    source = (
        entry.pricing.source
        if entry.pricing.source and OFFICIAL.match(entry.pricing.source)
        else None
    )
    pricing: dict[str, Any] = {
        "currency": "USD",
        "input_per_mtok": entry.pricing.input_per_mtok,
        "output_per_mtok": entry.pricing.output_per_mtok,
    }
    if entry.pricing.cache_read_per_mtok:
        pricing["cache_read_per_mtok"] = entry.pricing.cache_read_per_mtok
    pricing["source"] = source or "https://platform.claude.com/docs/en/about-claude/pricing"
    pricing["verified_on"] = (entry.pricing.verified_on or date.today()).isoformat()
    body = {
        "id": entry.model_id, "provider": "anthropic", "account_provider": "claude",
        "display_name": entry.display_name, "status": "unverified",
        "capabilities": {
            "thinking": "adaptive_always_on",
            "provider_effort_levels": levels,
            "effort_levels": [lv for lv in levels if lv != "max"] or levels,
            "default_effort": "medium" if "medium" in levels else levels[0],
            "structured_output": True, "forced_tool_choice": False, "prefill": False,
            "sampling_parameters": False, "max_output_tokens": caps.max_output_tokens,
            "context_window_tokens": caps.max_input_tokens,
            "requires_30_day_retention": False, "streaming_recommended": False,
        },
        "pricing": pricing,
        "calibration": {"chars_per_token": 1.5, "tokens_per_candidate": None, "basis": None},
        "sources": [source] if source else [],
    }  # fmt: skip
    try:  # the exported entry must load into the reviewed registry as it stands
        research_models.ResearchModel.model_validate(body)
    except ValidationError as error:
        return None, [_error_text(error)[0]]
    return body, []


def research_entry_yaml(entry: ModelEntry) -> dict[str, Any]:
    body, issues = research_entry(entry)
    if body is None:
        return {"exportable": False, "issues": issues, "yaml": None}
    header = (
        "# Exported from the AI model registry (status: unverified). REVIEW REQUIRED before commit:\n"
        "# check every value against the official pages in `sources`, set forced_tool_choice / prefill /\n"
        "# sampling_parameters / requires_30_day_retention / default_effort from the docs, then set\n"
        "# status: verified in packages/maq-api/src/maq_api/factory/research_models.yaml (a reviewed code change).\n"
    )
    text = yaml.safe_dump([body], sort_keys=False, allow_unicode=True)
    return {"exportable": True, "issues": [], "yaml": header + text}


# --------------------------------------------------------------------------- start-up import
def _provider_of(model: str) -> str | None:
    for prefix, provider in (("gpt-", "gpt"), ("claude-", "claude"), ("gemini-", "gemini"),
                             ("deepseek", "deepseek")):  # fmt: skip
        if model.startswith(prefix):
            return provider
    return None


def imported_entries(accounts: list[AiAccount]) -> dict[str, dict[str, Any]]:
    """The entries the start-up import writes: today's behaviour as data (nothing changes).

    Sources: the reviewed research registry (verified prices and capabilities), the analysis
    price table ``ai_costs.DEFAULT_PRICES`` (list prices, NOT verified), the providers' default
    models and the current AI accounts' models (no price unless the table has one)."""
    from maq_api.factory import research_models
    from maq_api.services.ai_costs import DEFAULT_PRICES, PRICES_AS_OF

    out: dict[str, dict[str, Any]] = {}

    def add(provider: str, model: str, **fields: Any) -> None:
        key = entry_key(provider, model)
        if key in out or not re.match(MODEL_ID, model):
            return
        out[key] = ModelEntry.model_validate({
            "provider": provider, "model_id": model, "display_name": fields.pop("display_name", model),
            "roles": [f"analysis:{provider}", *fields.pop("extra_roles", [])], **fields,
        }).model_dump(mode="json")  # fmt: skip

    for entry in research_models.registry().models:
        if entry.status != "verified" or entry.pricing is None:
            continue
        caps, price = entry.capabilities, entry.pricing
        add(entry.account_provider, entry.id, display_name=entry.display_name,
            extra_roles=["research_generator"], research_capable=True,
            capabilities={"structured_output": caps.structured_output,
                          "reasoning_effort_levels": list(caps.provider_effort_levels),
                          "thinking_mode": caps.thinking,
                          "max_input_tokens": caps.context_window_tokens,
                          "max_output_tokens": caps.max_output_tokens},
            pricing={"input_per_mtok": price.input_per_mtok, "output_per_mtok": price.output_per_mtok,
                     "cache_read_per_mtok": price.cache_read_per_mtok,
                     "cache_write_per_mtok": price.cache_write_5m_per_mtok,
                     "source": price.source, "verified_on": price.verified_on.isoformat(),
                     "verified": True},
            notes="imported from factory/research_models.yaml (reviewed)")  # fmt: skip
    for model, (pin, pout) in DEFAULT_PRICES.items():
        provider = _provider_of(model)
        if provider is None:
            continue
        add(provider, model, pricing={
            "input_per_mtok": pin, "output_per_mtok": pout,
            "source": f"services/ai_costs.py DEFAULT_PRICES (list price as of {PRICES_AS_OF}; "
                      "check the provider's pricing page)", "verified": False,
        }, notes="imported from the analysis price table")  # fmt: skip
    for info in providers.PROVIDERS.values():
        if info.default_model:
            add(
                info.id,
                info.default_model,
                notes="imported: the provider's default model (no price known)",
            )
    for account in accounts:
        if account.default_model:
            add(account.provider, account.default_model,
                notes="imported: an AI account's model (no price known)")  # fmt: skip
    return out


def import_current(session: Session) -> list[Any]:
    """Write the imported entries once (only while the registry is empty); the new versions."""
    if cv.documents(session, KIND):
        return []
    accounts = list(session.scalars(select(AiAccount).where(AiAccount.deleted_at.is_(None))))
    rows = []
    for key, content in sorted(imported_entries(accounts).items()):
        row = cv.propose(
            session, None, KIND, key, content, note="imported at start-up", system=True
        )
        rows.append(cv.activate(session, None, KIND, key, row.version, system=True))
    return rows

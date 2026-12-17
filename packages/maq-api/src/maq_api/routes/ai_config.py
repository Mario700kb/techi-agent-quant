"""Settings → AI Models, AI Profiles and Configuration history (v03.5.0).

Every write needs the ADR-0018 reauth (password + TOTP, or the session's 5-minute window) and
is a new version in ``config_versions`` (audited, attributed, diffable, rolled back by a new
version). Reads have no side effects.

The connection test of a registry entry is FREE by default: the provider's model list with the
key of the provider's enabled AI account (no prompt, no tokens; ``agent_probe`` semantics). A
test that would cost money (``paid: true``) needs ALL of: ``confirm_paid: true``, a fresh password
+ code in the same request (the reauth window does not count), the paid-analysis gates (server
ceiling and panel switch) and the entry's budget; it is one call with no retry and is never run
by the test suite (the probe function is replaced there).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy.orm import Session

from maq_api.db.models import DashboardSetting
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import REAUTH_WINDOW, Reauth, _reauth, _reauth_expires
from maq_api.routes.deps import Ctx, client_ip
from maq_api.security import audit
from maq_api.security.auth import AuthError
from maq_api.security.envelope import CredentialError, SealedSecret
from maq_api.services import ai_accounts, ai_profiles, ai_registry, providers
from maq_api.services import config_versions as cv

router = APIRouter(prefix="/config", tags=["config"])
TESTS_KEY = "ai_model_tests"  # dashboard_settings row: the last connection test per entry


class EntryBody(Reauth):
    entry: dict[str, Any]
    base_version: int | None = None
    apply: bool = True
    note: str | None = Field(default=None, max_length=255)


class TestBody(Reauth):
    paid: bool = False
    confirm_paid: bool = False


class ProfileBody(Reauth):
    profile: dict[str, Any]
    base_version: int | None = None
    note: str | None = Field(default=None, max_length=255)


class ActivateProfileBody(Reauth):
    version: int = Field(ge=1)
    confirm: bool = False
    note: str | None = Field(default=None, max_length=255)


class PromptBody(Reauth):
    text: str = Field(min_length=1, max_length=ai_profiles.MAX_PROMPT_CHARS)
    base_version: int | None = None
    note: str | None = Field(default=None, max_length=255)


class DecideBody(Reauth):
    confirm: bool = False


class RollbackBody(Reauth):
    to_version: int = Field(ge=1)
    confirm: bool = False
    note: str | None = Field(default=None, max_length=255)


def _refused(error: Exception) -> JSONResponse:
    if isinstance(error, AuthError):
        return error_response(error)
    if isinstance(error, cv.VersionError):
        return JSONResponse(error.body(), error.status)
    if isinstance(error, ai_accounts.ConfigError):
        return JSONResponse(error.body(), error.status)
    return JSONResponse({"error": "credential_store_error", "field": None,
                         "message": "the credential store refused the operation"}, 503)  # fmt: skip


def _needs_confirm(kind: str, confirm: bool) -> None:
    if kind == ai_profiles.SELECTION_KIND and confirm is not True:
        raise cv.VersionError(422, "confirmation_required",
                              "changing the live AI profile changes the live analysis: confirm it",
                              "confirm")  # fmt: skip


def _tests(db: Session) -> dict[str, Any]:
    row = db.get(DashboardSetting, TESTS_KEY)
    return dict(row.value) if row is not None else {}


def _models_body(request: Request, db: Session) -> dict[str, Any]:
    tests = _tests(db)
    models = [{**m, "last_test": tests.get(m["key"])} for m in ai_registry.list_views(db)]
    return {
        "models": models,
        "providers": list(providers.PROVIDER_IDS),
        "roles": list(ai_registry.ROLES),
        "effort_levels": list(ai_registry.EFFORTS),
        "thinking_modes": list(ai_registry.THINKING_MODES),
        "max_retries_bound": ai_registry.MAX_RETRIES_BOUND,
        "retry_policy": ai_registry.RETRY_NOTE,
        "research_options": ai_registry.research_options(db),
        "reauth_expires_at": _reauth_expires(request, db),
        "reauth_window_seconds": int(REAUTH_WINDOW.total_seconds()),
    }  # fmt: skip


# --------------------------------------------------------------------------- AI models
@router.get("/ai-models")
def list_models(request: Request, ctx: Ctx) -> dict[str, Any]:
    with ctx.database.session() as db:
        return _models_body(request, db)


@router.get("/ai-models/research-options")
def research_options(ctx: Ctx) -> dict[str, Any]:
    """For the research lab: registry entries a NEW campaign may offer (see ai_registry)."""
    with ctx.database.session() as db:
        return {"options": ai_registry.research_options(db),
                "rule": "pre-registration still needs a verified entry in the reviewed "
                        "factory/research_models.yaml (preregistrable = true)"}  # fmt: skip


@router.get("/ai-models/{key}/research-entry")
def research_entry(key: str, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        content = cv.active_content(db, ai_registry.KIND, key)
        if content is None:
            return JSONResponse(
                {"error": "not_found", "field": None, "message": f"no entry {key}"}, 404
            )
        return JSONResponse(ai_registry.research_entry_yaml(ai_registry.parse(content)))


def _save_entry(request: Request, ctx: Ctx, body: EntryBody, key: str | None) -> JSONResponse:
    refused: Exception | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            with db.begin_nested():  # a refusal undoes the change, never the reauth (TOTP step)
                row = ai_registry.save(db, operator.id, body.entry, key=key,
                                       base_version=body.base_version, apply=body.apply, note=body.note)  # fmt: skip
            saved = cv.view(row)
        except (AuthError, cv.VersionError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    ctx.bump()
    return JSONResponse(saved, 201 if key is None else 200)


@router.post("/ai-models")
def create_model(body: EntryBody, request: Request, ctx: Ctx) -> JSONResponse:
    return _save_entry(request, ctx, body, None)


@router.put("/ai-models/{key}")
def update_model(key: str, body: EntryBody, request: Request, ctx: Ctx) -> JSONResponse:
    return _save_entry(request, ctx, body, key)


def paid_probe(entry: ai_registry.ModelEntry, key: str, deepseek_base_url: str | None,
               timeout: float) -> dict[str, Any]:  # fmt: skip
    """ONE billed request that proves the model answers (tiny output budget, no retry).

    Never called by the test suite (replaced there); reached only through ``test_model`` with
    every gate passed."""
    from maq_api.services import api_agents

    if entry.provider == "claude":
        complete = api_agents.claude_completion(key, entry.model_id, timeout, max_tokens=64)
    elif entry.provider == "gemini":
        complete = api_agents.gemini_completion(key, entry.model_id, timeout)
    else:
        base_url = (
            providers.deepseek_endpoint(key, deepseek_base_url)[1]
            if entry.provider == "deepseek"
            else providers.NVIDIA_API_URL
            if entry.provider == "nvidia"
            else None
        )
        complete = api_agents.openai_completion(key, entry.model_id, timeout, base_url=base_url)
    try:
        call = complete("Answer with the single word OK.", "OK?")
        return {"state": "yes", "detail": "the model answered (billed call)", "usage": call.usage,
                "served_model": call.model}  # fmt: skip
    except api_agents.ProviderOutputError as error:  # cut off / refused: it still answered
        return {"state": "yes", "detail": f"the model answered but not usefully ({error})"[:255],
                "usage": error.usage}  # fmt: skip
    except Exception as error:  # classified like the free test; never re-raised with key material
        result = providers._classify(error)
        return {"state": result.state, "detail": result.detail, "usage": None}


@router.post("/ai-models/{key}/test")
def test_model(key: str, body: TestBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Free connection check (default) or, with every gate, one billed call."""
    refused: Exception | None = None
    sealed: SealedSecret | None = None
    entry: ai_registry.ModelEntry | None = None
    with ctx.database.session() as db:
        try:
            if body.paid:
                if body.confirm_paid is not True:
                    raise cv.VersionError(422, "confirmation_required",
                                          "a billed test needs confirm_paid: true", "confirm_paid")  # fmt: skip
                if body.password is None or body.code is None:  # the window never covers a cost
                    raise AuthError(403, "reauth_required")
            operator = _reauth(ctx, request, db, body)
            content = cv.active_content(db, ai_registry.KIND, key)
            if content is None:
                raise cv.VersionError(404, "not_found", f"no registry entry {key}")
            entry = ai_registry.parse(content)
            if body.paid:
                if not ctx.analysis.paid_enabled:
                    raise cv.VersionError(409, "paid_disabled", "paid analysis is off (server ceiling "
                                          "or panel switch): no billed test")  # fmt: skip
                budget = ai_registry.budget_refusal(db, entry.provider, entry.model_id)
                if budget:
                    raise cv.VersionError(409, "budget", budget)
            account = ctx.analysis.enabled_accounts(db).get(entry.provider)
            if account is not None:
                sealed = ai_accounts.sealed_key(db, account)
            actor = operator.id
        except (AuthError, cv.VersionError, ai_accounts.ConfigError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    assert entry is not None
    result = _run_test(ctx, entry, sealed, paid=body.paid)
    with ctx.database.session() as db:
        tests = _tests(db)
        tests[key] = {**result, "at": datetime.now(UTC).isoformat()}
        row = db.get(DashboardSetting, TESTS_KEY)
        if row is None:
            db.add(DashboardSetting(key=TESTS_KEY, value=tests))
        else:
            row.value = tests
        audit.append(db, action="config.ai_model_tested", target_type=ai_registry.KIND, target_id=key,
                     actor=actor, ip=client_ip(request), severity="warning" if body.paid else "info",
                     summary=f"{key} {'BILLED' if body.paid else 'free'} test: "
                     f"{result.get('model_accessible', {}).get('state') or result.get('state')}",
                     details={"paid": body.paid, "prompt_sent": result.get("prompt_sent"),
                              "usage": result.get("usage")})  # fmt: skip
    return JSONResponse({"key": key, **tests[key]})


def _run_test(ctx: Ctx, entry: ai_registry.ModelEntry, sealed: SealedSecret | None, *,
              paid: bool) -> dict[str, Any]:  # fmt: skip
    if sealed is None:
        return {"kind": "paid" if paid else "free", "state": "unverified", "prompt_sent": False,
                "detail": f"no enabled {entry.provider} AI account: nothing was checked "
                          "(Settings → AI Providers)", "cost_usd": 0.0}  # fmt: skip
    store = ctx.auth.store()
    if store is None:
        return {"kind": "free", "state": "unverified", "prompt_sent": False,
                "detail": "the credential store is unavailable", "cost_usd": 0.0}  # fmt: skip
    config = ctx.config()
    base_url = config.deepseek.api.base_url if config is not None else None
    try:
        with store.use(sealed) as secret:
            key = bytes(secret).decode()
            if paid:
                timeout = float(entry.request.timeout_seconds or 60)
                return {
                    "kind": "paid",
                    "prompt_sent": True,
                    **paid_probe(entry, key, base_url, timeout),
                }
            nvidia = entry.provider == "nvidia" or (
                entry.provider == "deepseek"
                and providers.deepseek_endpoint(key, base_url)[0] == "nvidia"
            )
            result = providers.free_test(entry.provider, key, deepseek_base_url=base_url)
    except CredentialError:
        return {"kind": "free", "state": "unverified", "prompt_sent": False,
                "detail": "the stored key could not be decrypted", "cost_usd": 0.0}  # fmt: skip
    return {**ai_registry.free_check(entry, result, nvidia=nvidia), "state": result.state,
            "detail": result.detail, "latency_ms": result.latency_ms}  # fmt: skip


# --------------------------------------------------------------------------- AI profiles
@router.get("/ai-profiles")
def list_profiles(request: Request, ctx: Ctx) -> dict[str, Any]:
    with ctx.database.session() as db:
        body = ai_profiles.overview(db)
        accounts = ctx.analysis.enabled_accounts(db)
        body["account_models"] = {name: a.default_model for name, a in accounts.items()}
        body["models"] = [{"key": m["key"], "provider": m["provider"], "model_id": m["model_id"],
                           "display_name": m["display_name"], "enabled": m["enabled"], "roles": m["roles"]}
                          for m in ai_registry.list_views(db)]  # fmt: skip
        body["reauth_expires_at"] = _reauth_expires(request, db)
        body["reauth_window_seconds"] = int(REAUTH_WINDOW.total_seconds())
    body["fusion_file"] = _fusion_file(ctx)
    return body


def _fusion_file(ctx: Ctx) -> dict[str, Any] | None:
    """fusion_config.yaml's weights / thresholds / quorum (what an override starts from)."""
    config = ctx.config()
    if config is None:
        return None
    fusion = config.fusion
    return {"weights": dict(fusion.voting.default_weights),
            "thresholds": fusion.voting.thresholds.model_dump(),
            "min_agreeing_agents": fusion.quorum.min_agreeing_agents,
            "regime_min_agreement_ratio": fusion.regime_agreement.min_agreement_ratio}  # fmt: skip


@router.post("/ai-profiles/{key}")
def save_profile(key: str, body: ProfileBody, request: Request, ctx: Ctx) -> JSONResponse:
    """A new version of a profile (created when the key is new). It is NOT live until activated."""
    refused: Exception | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            with db.begin_nested():
                row = ai_profiles.save_profile(db, operator.id, key, body.profile,
                                               base_version=body.base_version, note=body.note)  # fmt: skip
            saved = cv.view(row)
        except (AuthError, cv.VersionError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    return JSONResponse(saved, 201)


@router.post("/ai-profiles/{key}/activate")
def activate_profile(
    key: str, body: ActivateProfileBody, request: Request, ctx: Ctx
) -> JSONResponse:
    refused: Exception | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            with db.begin_nested():
                row = ai_profiles.activate_profile(db, operator.id, key, body.version,
                                                   confirm=body.confirm, note=body.note)  # fmt: skip
            saved = cv.view(row)
        except (AuthError, cv.VersionError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    ctx.bump()
    return JSONResponse(saved)


@router.post("/ai-prompts/{key}")
def save_prompt(key: str, body: PromptBody, request: Request, ctx: Ctx) -> JSONResponse:
    refused: Exception | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            with db.begin_nested():
                row = ai_profiles.save_prompt(db, operator.id, key, body.text,
                                              base_version=body.base_version, note=body.note)  # fmt: skip
            saved = cv.view(row, with_content=False)
        except (AuthError, cv.VersionError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    return JSONResponse(saved, 201)


# --------------------------------------------------------------------------- history (generic)
@router.get("/versions")
def list_kinds(request: Request, ctx: Ctx) -> dict[str, Any]:
    with ctx.database.session() as db:
        return {"kinds": [{"kind": s.kind, "mode": s.mode, "label": s.label,
                           "documents": cv.documents(db, s.kind)} for s in cv.kinds()],
                "reauth_expires_at": _reauth_expires(request, db),
                "reauth_window_seconds": int(REAUTH_WINDOW.total_seconds())}  # fmt: skip


@router.get("/versions/{kind}/{key}")
def document_history(kind: str, key: str, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        try:
            spec = cv.spec(kind)
            return JSONResponse({"kind": kind, "key": key, "mode": spec.mode,
                                 "versions": cv.history(db, kind, key)})  # fmt: skip
        except cv.VersionError as error:
            return _refused(error)


@router.get("/versions/{kind}/{key}/diff")
def document_diff(kind: str, key: str, ctx: Ctx, a: int = Query(ge=1),
                  b: int = Query(ge=1)) -> JSONResponse:  # fmt: skip
    with ctx.database.session() as db:
        try:
            return JSONResponse(cv.diff_versions(db, kind, key, a, b))
        except cv.VersionError as error:
            return _refused(error)


@router.get("/versions/{kind}/{key}/{version}")
def document_version(kind: str, key: str, version: int, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        try:
            cv.spec(kind)
            return JSONResponse(cv.view(cv.get_version(db, kind, key, version)))
        except cv.VersionError as error:
            return _refused(error)


def _decide(request: Request, ctx: Ctx, body: Reauth, work: Any) -> JSONResponse:
    refused: Exception | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            with db.begin_nested():
                row = work(db, operator.id)
            saved = cv.view(row)
        except (AuthError, cv.VersionError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    ctx.bump()
    return JSONResponse(saved)


@router.post("/versions/{kind}/{key}/{version}/activate")
def activate_version(kind: str, key: str, version: int, body: DecideBody, request: Request,
                     ctx: Ctx) -> JSONResponse:  # fmt: skip
    def work(db: Session, actor: str) -> Any:
        _needs_confirm(kind, body.confirm)
        return cv.activate(db, actor, kind, key, version)

    return _decide(request, ctx, body, work)


@router.post("/versions/{kind}/{key}/{version}/discard")
def discard_version(kind: str, key: str, version: int, body: DecideBody, request: Request,
                    ctx: Ctx) -> JSONResponse:  # fmt: skip
    return _decide(request, ctx, body, lambda db, actor: cv.discard(db, actor, kind, key, version))


@router.post("/versions/{kind}/{key}/rollback")
def rollback_version(kind: str, key: str, body: RollbackBody, request: Request,
                     ctx: Ctx) -> JSONResponse:  # fmt: skip
    def work(db: Session, actor: str) -> Any:
        _needs_confirm(kind, body.confirm)
        return cv.rollback(db, actor, kind, key, to_version=body.to_version, note=body.note)

    return _decide(request, ctx, body, work)

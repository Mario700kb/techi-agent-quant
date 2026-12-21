"""Settings → AI Providers: UI-managed AI accounts and their API keys (ADR-0018).

Every write (create, settings change, key store/replace/delete, enable/disable, test, delete)
needs a fresh reauth: the password **and** a TOTP code in the request, or, within
``REAUTH_WINDOW`` (5 minutes) after such a check **in the same session**, nothing more
(ADR-0018 Amendment 1). The window is fixed (using it does not extend it), the TOTP code stays
single-use, and a stolen session cookie without a fresh check changes nothing. Keys are write-only: no response, log line,
audit event or error ever contains one.

The free connection test lists the provider's models (no prompt, no tokens). It runs outside
the database session, so a slow provider never holds a transaction open. A configured key
never starts a paid call by itself: the analysis gates (ADR-0011) are unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.orm import Session

from maq_api.db.models import AiAccount, Operator, OperatorSession
from maq_api.routes.auth import error_response
from maq_api.routes.deps import Ctx, client_ip
from maq_api.security.auth import AuthError
from maq_api.security.envelope import CredentialError, SealedSecret
from maq_api.services import ai_accounts, providers
from maq_api.services.ai_accounts import ConfigError

router = APIRouter(prefix="/config", tags=["config"])
REAUTH_WINDOW = timedelta(minutes=5)


class Reauth(BaseModel):
    """Password + TOTP code; both may be left out inside the session's reauth window."""

    password: SecretStr | None = Field(default=None, min_length=1, max_length=256)
    code: str | None = Field(default=None, min_length=1, max_length=16)


class AccountCreate(Reauth):
    provider: str = Field(min_length=1, max_length=16)
    name: str = Field(min_length=1, max_length=64)
    default_model: str | None = Field(default=None, max_length=64)
    timeout_seconds: int | None = None
    daily_call_limit: int | None = None
    api_key: SecretStr | None = Field(default=None, max_length=512)


class AccountUpdate(Reauth):
    version: int
    name: str | None = Field(default=None, max_length=64)
    default_model: str | None = Field(default=None, max_length=64)
    timeout_seconds: int | None = None
    daily_call_limit: int | None = None
    enabled: bool | None = None
    # v03.25.0: needed only to enable an NVIDIA account (recorded in the audit log)
    usage_basis: Literal["subscription", "evaluation"] | None = None
    data_handling_confirmed: bool | None = None


class PaidSwitchBody(Reauth):
    enabled: bool


class KeyBody(Reauth):
    api_key: SecretStr = Field(min_length=1, max_length=512)


@dataclass
class _Pending:
    """A free test to run after the first session committed."""

    account_id: str
    provider: str
    sealed: SealedSecret


def _reauth(ctx: Ctx, request: Request, db: Session, body: Reauth) -> Operator:
    row = db.get(OperatorSession, request.state.session_id)
    assert row is not None
    if body.password is not None and body.code is not None:
        return ctx.auth.reauth(db, row, body.password.get_secret_value(), body.code,
                               client_ip(request))  # fmt: skip
    operator = ctx.auth.recent_reauth(db, row, REAUTH_WINDOW)
    if operator is None:  # 403, not 401: the session itself is fine
        raise AuthError(403, "reauth_required")
    return operator


def _reauth_expires(request: Request, db: Session) -> str | None:
    row = db.get(OperatorSession, request.state.session_id)
    if row is None or row.reauth_at is None:
        return None
    return (row.reauth_at + REAUTH_WINDOW).isoformat()


def _config_error(error: ConfigError | CredentialError) -> JSONResponse:
    if isinstance(error, ConfigError):
        return JSONResponse(error.body(), error.status)
    return JSONResponse({"error": "credential_store_error", "field": None,
                         "message": "the credential store refused the operation"}, 503)  # fmt: skip


def _deepseek_base_url(ctx: Ctx) -> str | None:
    config = ctx.config()
    return config.deepseek.api.base_url if config is not None else None


def _run_test(ctx: Ctx, pending: _Pending) -> providers.TestResult:
    store = ctx.auth.store()
    if store is None:
        return providers.TestResult("unverified", "the credential store is unavailable")
    try:
        with store.use(pending.sealed) as secret:
            key = bytes(secret).decode()
            return providers.free_test(pending.provider, key,
                                       deepseek_base_url=_deepseek_base_url(ctx))  # fmt: skip
    except CredentialError:
        return providers.TestResult("unverified", "the stored key could not be decrypted")


def _record(ctx: Ctx, actor: str, pending: _Pending, result: providers.TestResult) -> None:
    with ctx.database.session() as db:
        account = db.get(AiAccount, pending.account_id)
        if account is not None and account.deleted_at is None:
            ai_accounts.record_test(db, actor, account, result)


def _account_response(ctx: Ctx, account_id: str, status: int = 200,
                      extra: dict[str, Any] | None = None) -> JSONResponse:  # fmt: skip
    with ctx.database.session() as db:
        account = db.get(AiAccount, account_id)
        if account is None or account.deleted_at is not None:
            return JSONResponse({"error": "not_found"}, 404)
        body = ai_accounts.view(db, account) | (extra or {})
    return JSONResponse(body, status)


# --------------------------------------------------------------------------- reads
@router.get("/ai-providers")
def list_providers(ctx: Ctx) -> dict[str, Any]:
    return {
        "providers": [providers.info_view(p) for p in providers.PROVIDER_IDS],
        "paid_analysis_allowed": ctx.analysis.paid_allowed,  # the server switch (ceiling)
        "paid_analysis_switch": ctx.analysis.paid_switch(),  # the panel switch
        "paid_analysis_enabled": ctx.analysis.paid_enabled,  # both on
        "notice": ("A stored key never starts a paid call by itself. Paid analysis needs the "
                   "server switch, an enabled account, a request and a one-time confirmation."),
    }  # fmt: skip


@router.get("/ai-accounts")
def list_accounts(request: Request, ctx: Ctx) -> dict[str, Any]:
    with ctx.database.session() as db:
        return {"accounts": ai_accounts.list_views(db),
                "reauth_expires_at": _reauth_expires(request, db),
                "reauth_window_seconds": int(REAUTH_WINDOW.total_seconds())}  # fmt: skip


@router.get("/ai-accounts/{account_id}")
def get_account(account_id: str, ctx: Ctx) -> JSONResponse:
    return _account_response(ctx, account_id)


class ScheduleBody(Reauth):
    enabled: bool | None = None
    interval_minutes: int | None = None
    instruments: list[str] | None = None
    timeframe: str | None = None
    agents: list[str] | None = None
    max_runs_per_day: int | None = None


ScheduleProfile = Annotated[str, Query(pattern="^(mt5|binance_spot)$")]


def _schedule_instruments(ctx: Ctx, profile: str) -> list[str]:
    """Each schedule profile takes only its own market's instruments (crypto plan phase 0)."""
    if profile == "binance_spot":
        crypto = ctx.analysis.crypto
        return list(crypto.feed.symbols) if crypto is not None and crypto.feed.active else []
    return list(ctx.monitor.instruments)


@router.get("/analysis-schedule")
def get_schedule(ctx: Ctx, profile: ScheduleProfile = "mt5") -> dict[str, Any]:

    with ctx.database.session() as db:
        return _schedule_view(db, ctx, profile)


def _schedule_view(db: Any, ctx: Ctx, profile: str) -> dict[str, Any]:
    """The schedule and, for every research agent, what bounds its scheduled runs a day (account, daily call limit,
    daily budget, estimated cost of a call): the dashboard checks its draft with the server's rule before saving."""
    from maq_api.services import analysis_schedule
    from maq_api.services.analysis import RESEARCH_AGENTS

    body = analysis_schedule.view(db, ctx.analysis.paid_enabled, analysis_schedule.PROFILES[profile],
                                  _schedule_instruments(ctx, profile))  # fmt: skip
    body["agent_quotas"] = ctx.analysis.schedule_quotas(db, list(RESEARCH_AGENTS))
    body["shared_runs"] = analysis_schedule.shared_runs(db, analysis_schedule.PROFILES[profile])
    config = body["config"]
    body["quota_problems"] = analysis_schedule.quota_problems(body["agent_quotas"], list(config["agents"]),
                                                              int(config["max_runs_per_day"]), body["shared_runs"])  # fmt: skip
    return body


# --------------------------------------------------------------------------- writes
@router.put("/analysis-schedule")
def set_schedule(body: ScheduleBody, request: Request, ctx: Ctx,
                 profile: ScheduleProfile = "mt5") -> JSONResponse:  # fmt: skip
    """Scheduled real analysis (ADR-0018 Amendment 3). Turning it on is the cost confirmation."""
    from maq_api.services import analysis_schedule
    from maq_api.services.analysis import RESEARCH_AGENTS, TIMEFRAMES

    changes = body.model_dump(exclude={"password", "code"}, exclude_unset=True)
    refused: AuthError | ConfigError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            clean = analysis_schedule.validate(
                changes, instruments=_schedule_instruments(ctx, profile),
                timeframes=list(TIMEFRAMES), agents=list(RESEARCH_AGENTS),
                runs_cap=analysis_schedule.PROFILES[profile].runs_cap)  # fmt: skip
            # checked before saving (operator 2026-12-21): every chosen agent's account must carry the daily maximum
            # (one call a run) within its call limit and its model's daily budget; else it would be left out of the
            # later analyses of the day. Checked when the agents, the daily maximum or the switch change.
            if {"agents", "max_runs_per_day"} & set(clean) or clean.get("enabled") is True:
                stored = analysis_schedule.load(db, analysis_schedule.PROFILES[profile])
                chosen = list(clean.get("agents") or stored["agents"])
                runs = int(clean.get("max_runs_per_day") or stored["max_runs_per_day"])
                problems = analysis_schedule.quota_problems(
                    ctx.analysis.schedule_quotas(db, chosen), chosen, runs,
                    analysis_schedule.shared_runs(db, analysis_schedule.PROFILES[profile]))  # fmt: skip
                if problems:  # the first to fix; the dashboard lists every agent's check before saving
                    order = ("agent_not_ready", "agent_limit_too_low", "agent_budget_too_low")
                    first = min(problems.values(), key=lambda p: order.index(p["code"]))
                    raise ConfigError(409, first["code"], first["message"],
                                      "max_runs_per_day" if first["code"] != "agent_not_ready" else "agents")  # fmt: skip
            analysis_schedule.update(db, operator.id, clean, paid_allowed=ctx.analysis.paid_allowed,
                                     profile=analysis_schedule.PROFILES[profile],
                                     allowed=_schedule_instruments(ctx, profile))  # fmt: skip
        except (AuthError, ConfigError) as error:
            refused = error
    if isinstance(refused, AuthError):
        return error_response(refused)
    if refused is not None:
        return _config_error(refused)
    ctx.bump()
    with ctx.database.session() as db:
        return JSONResponse(_schedule_view(db, ctx, profile))


class EngineHaltBody(Reauth):
    halted: bool
    mode: str = Field(default="halt_new", pattern="^(halt_new|flatten)$")
    reason: str = Field(default="", max_length=200)


def _set_halt(engine: str, name: str, body: EngineHaltBody, request: Request, ctx: Ctx) -> JSONResponse | None:
    """Engage or release one engine's own kill switch. The answer of a refusal, else None.

    Stopping needs no reauth (safety first). Resuming needs the admin reauth. Recorded in the
    audit log and as a kill-switch event. The global kill switch is not changed from here.
    """
    from maq_api.security import audit
    from maq_api.services.engine_guard import engine_switch
    from maq_api.status import EventCategory, Severity
    from maq_risk.models import KillSwitchMode

    switch = engine_switch(engine)
    refused: AuthError | None = None
    with ctx.database.session() as db:
        row = db.get(OperatorSession, request.state.session_id)
        try:
            operator = _reauth(ctx, request, db, body) if not body.halted else None
        except AuthError as error:
            refused = error
        else:
            actor = operator.id if operator is not None else (row.operator_id if row else None)
            if body.halted:
                # an emergency stop stays one until the operator resumes: a later plain stop never takes it back
                held = switch.state()
                flatten = held is not None and held.mode is KillSwitchMode.FLATTEN
                state = switch.engage(KillSwitchMode.FLATTEN if flatten else KillSwitchMode(body.mode), body.reason or "stopped from the dashboard",
                                      by="dashboard")  # fmt: skip
                summary = f"{name} engine stopped ({state.mode.value}): {state.reason}"
            else:
                switch.release()
                summary = f"{name} engine resumed"
            audit.append(db, action=f"config.{name}_halt" if body.halted else f"config.{name}_resume",
                         target_type="engine", target_id=engine, actor=actor,
                         ip=client_ip(request), severity="warning", summary=summary)  # fmt: skip
            ctx.recorder.record(db, EventCategory.KILL_SWITCH,
                                Severity.CRITICAL if body.halted else Severity.WARNING,
                                f"{name}_engine_halted" if body.halted else f"{name}_engine_resumed",
                                summary)  # fmt: skip
    return error_response(refused) if refused is not None else None


@router.put("/crypto-halt")
def set_crypto_halt(body: EngineHaltBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Stop or resume the Binance crypto engine only (crypto plan phase 0); MT5 is untouched."""
    refusal = _set_halt("binance_spot", "crypto", body, request, ctx)
    if refusal is not None:
        return refusal
    ctx.bump_market()
    from fastapi.encoders import jsonable_encoder

    return JSONResponse(jsonable_encoder(ctx.binance.health()))


@router.put("/intraday-halt")
def set_intraday_halt(body: EngineHaltBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Stop or resume Intraday PAPER only (OD-47). ``flatten`` also closes its open virtual position at the next
    fresh quote of its terminal. Scalping, crypto and the global kill switch are untouched; nothing reaches a broker."""
    from maq_api.services.engine_guard import intraday_halt

    refusal = _set_halt("mt5", "intraday", body, request, ctx)
    if refusal is not None:
        return refusal
    ctx.bump()
    return JSONResponse(intraday_halt())


@router.put("/paid-analysis")
def set_paid_analysis(body: PaidSwitchBody, request: Request, ctx: Ctx) -> JSONResponse:
    """The panel switch for real AI analysis (ADR-0018 Amendment 2). Within the server switch."""
    from maq_api.services.analysis import AnalysisError

    refused: AuthError | None = None
    blocked: AnalysisError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            ctx.analysis.set_paid_switch(db, body.enabled, operator.id)
        except AuthError as error:
            refused = error
        except AnalysisError as error:
            blocked = error
    if refused is not None:
        return error_response(refused)
    if blocked is not None:
        return JSONResponse(
            {"error": "server_disabled", "field": "enabled", "message": str(blocked)}, 409
        )
    ctx.bump()
    return JSONResponse({"paid_analysis_allowed": ctx.analysis.paid_allowed,
                         "paid_analysis_switch": ctx.analysis.paid_switch(),
                         "paid_analysis_enabled": ctx.analysis.paid_enabled})  # fmt: skip


@router.post("/ai-accounts")
def create_account(body: AccountCreate, request: Request, ctx: Ctx) -> JSONResponse:
    refused: AuthError | ConfigError | CredentialError | None = None
    pending: _Pending | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            if body.api_key is not None:  # validate before anything is created
                try:
                    providers.validate_key_shape(body.provider, body.api_key.get_secret_value())
                except providers.KeyShapeError as error:
                    raise ConfigError(422, "invalid_key", str(error), "api_key") from None
            model = body.default_model
            if (body.provider == "deepseek" and not model and body.api_key is not None
                    and not body.api_key.get_secret_value().strip().startswith(
                        providers.NVIDIA_KEY_PREFIX)):  # fmt: skip
                model = ""  # the DeepSeek API: chosen from the test's model list, not NVIDIA's name
            account = ai_accounts.create(
                db, operator.id, provider=body.provider, name=body.name,
                default_model=model, timeout_seconds=body.timeout_seconds,
                daily_call_limit=body.daily_call_limit,
            )  # fmt: skip
            if body.api_key is not None:
                store = ctx.auth.store()
                assert store is not None  # reauth refuses without a store
                ai_accounts.set_key(db, operator.id, account.id,
                                    body.api_key.get_secret_value(), store)  # fmt: skip
                pending = _Pending(account.id, account.provider,
                                   ai_accounts.sealed_key(db, account))  # fmt: skip
            actor, account_id = operator.id, account.id
        except (AuthError, ConfigError) as error:
            refused = error  # validation runs before any change: committing keeps only reauth
        except CredentialError as error:
            refused = error
            db.rollback()  # the account was already flushed: undo all of it
    if isinstance(refused, AuthError):
        return error_response(refused)
    if refused is not None:
        return _config_error(refused)
    if pending is not None:
        _record(ctx, actor, pending, _run_test(ctx, pending))
    return _account_response(ctx, account_id, 201)


@router.put("/ai-accounts/{account_id}")
def update_account(account_id: str, body: AccountUpdate, request: Request,
                   ctx: Ctx) -> JSONResponse:  # fmt: skip
    """Settings and enable/disable. Enabling runs the free test first and needs it to pass."""
    changes = body.model_dump(exclude={"password", "code", "version", "usage_basis", "data_handling_confirmed"},
                              exclude_unset=True)  # fmt: skip
    enabling = changes.get("enabled") is True
    refused: AuthError | ConfigError | CredentialError | None = None
    pending: _Pending | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            actor = operator.id
            account = ai_accounts.get(db, account_id)
            if body.version != account.version:
                raise ConfigError(409, "version_conflict",
                                  "the account changed meanwhile; reload it")  # fmt: skip
            if enabling and not account.enabled:
                ai_accounts.check_usage(account, body.usage_basis, body.data_handling_confirmed)
                pending = _Pending(account.id, account.provider,
                                   ai_accounts.sealed_key(db, account))  # fmt: skip
            else:
                ai_accounts.update(db, actor, account_id, version=body.version, changes=changes)
        except (AuthError, ConfigError, CredentialError) as error:
            refused = error
    if isinstance(refused, AuthError):
        return error_response(refused)
    if refused is not None:
        return _config_error(refused)
    if pending is None:
        return _account_response(ctx, account_id)
    result = _run_test(ctx, pending)
    with ctx.database.session() as db:
        try:
            account = ai_accounts.get(db, account_id)
            if account.version != body.version:
                raise ConfigError(
                    409, "version_conflict", "the account changed meanwhile; reload it"
                )
            ai_accounts.record_test(db, actor, account, result)
            if result.state == "no":
                raise ConfigError(409, "test_failed", f"not enabled: {result.detail}", "enabled")
            ai_accounts.update(db, actor, account_id, version=account.version, changes=changes,
                               usage_basis=body.usage_basis, data_handling=body.data_handling_confirmed)  # fmt: skip
        except ConfigError as error:
            refused = error
    if refused is not None:
        return _config_error(refused)
    return _account_response(ctx, account_id)


@router.put("/ai-accounts/{account_id}/key")
def set_key(account_id: str, body: KeyBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Store or replace the key (a new encrypted row), then run the free test."""
    refused: AuthError | ConfigError | CredentialError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            store = ctx.auth.store()
            assert store is not None
            account = ai_accounts.set_key(db, operator.id, account_id,
                                          body.api_key.get_secret_value(), store)  # fmt: skip
            pending = _Pending(account.id, account.provider, ai_accounts.sealed_key(db, account))
            actor = operator.id
        except (AuthError, ConfigError, CredentialError) as error:
            refused = error  # set_key seals before it changes anything
    if isinstance(refused, AuthError):
        return error_response(refused)
    if refused is not None:
        return _config_error(refused)
    _record(ctx, actor, pending, _run_test(ctx, pending))
    return _account_response(ctx, account_id)


@router.post("/ai-accounts/{account_id}/test")
def test_account(account_id: str, body: Reauth, request: Request, ctx: Ctx) -> JSONResponse:
    """The free test again (models list; no prompt, no tokens, no cost)."""
    refused: AuthError | ConfigError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            account = ai_accounts.get(db, account_id)
            pending = _Pending(account.id, account.provider, ai_accounts.sealed_key(db, account))
            actor = operator.id
        except (AuthError, ConfigError) as error:
            refused = error
    if isinstance(refused, AuthError):
        return error_response(refused)
    if refused is not None:
        return _config_error(refused)
    _record(ctx, actor, pending, _run_test(ctx, pending))
    return _account_response(ctx, account_id)


@router.post("/ai-accounts/{account_id}/key/delete")
def delete_key(account_id: str, body: Reauth, request: Request, ctx: Ctx) -> JSONResponse:
    """Delete the key (soft delete of the encrypted row); the account is disabled."""
    refused: AuthError | ConfigError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            ai_accounts.delete_key(db, operator.id, account_id)
        except (AuthError, ConfigError) as error:
            refused = error
    if isinstance(refused, AuthError):
        return error_response(refused)
    if refused is not None:
        return _config_error(refused)
    return _account_response(ctx, account_id)


@router.post("/ai-accounts/{account_id}/delete")
def delete_account(account_id: str, body: Reauth, request: Request, ctx: Ctx) -> JSONResponse:
    refused: AuthError | ConfigError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            ai_accounts.delete(db, operator.id, account_id)
        except (AuthError, ConfigError) as error:
            refused = error
    if isinstance(refused, AuthError):
        return error_response(refused)
    if refused is not None:
        return _config_error(refused)
    return JSONResponse({"deleted": account_id})

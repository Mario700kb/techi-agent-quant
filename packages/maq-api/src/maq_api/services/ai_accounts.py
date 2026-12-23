"""AI accounts managed from the dashboard (ADR-0018; CONFIGURATION_CENTER §2, §4).

Rules enforced here (the routes add password + TOTP reauth on every write):

* New accounts are created **disabled**. Enabling needs a stored key whose last free test did
  not reject it, and at most one enabled account per provider (the one analysis uses).
* The API key lives only in ``credentials`` (AES-256-GCM, ``kind = "ai_api_key"``,
  ``owner_type = "ai_account"``). Views show ``display_hint`` and ``fingerprint`` only.
* Optimistic concurrency: an update must send the current ``version``.
* Every change and test is a ``config_audit_events`` entry (``credential.*`` as ADR-0018 §2
  names them, ``config.ai_account_*`` for the settings). No entry ever holds a key.
* Validation happens before any change, so a refused request changes nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AgentOutput,
    AiAccount,
    AiAccountTest,
    AnalysisRun,
    Credential,
    DashboardSetting,
)
from maq_api.security import audit
from maq_api.security.envelope import SealedSecret, SecretStore
from maq_api.security.rotation import sealed_of
from maq_api.services import providers

KIND = "ai_api_key"
OWNER = "ai_account"
MODEL_PATTERN = re.compile(r"^[A-Za-z0-9._:/-]{1,64}$")
NAME_PATTERN = re.compile(r"^[A-Za-z0-9 ._-]{1,64}$")
MAX_DAILY_LIMIT = 1000


#: v03.25.0: what the operator confirms before the NVIDIA agent can be enabled (docs/operations/ai-analysis.md)
USAGE_KEY = "nvidia_usage_approval"
USAGE_BASES = ("subscription", "evaluation")
NVIDIA_TERMS = {
    "name": "NVIDIA API Trial Terms of Service", "version": "2025-09-19",
    "url": "https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf",
}  # fmt: skip


class ConfigError(Exception):
    def __init__(self, status: int, code: str, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.field = status, code, message, field

    def body(self) -> dict[str, Any]:
        return {"error": self.code, "field": self.field, "message": self.message}


def _now() -> datetime:
    return datetime.now(UTC)


def _day_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


# --------------------------------------------------------------------------- validation
def _check_name(db: Session, name: str, account_id: str | None = None) -> str:
    value = name.strip()
    if not NAME_PATTERN.match(value):
        raise ConfigError(422, "invalid_name", "1-64 letters, digits, spaces, . _ -", "name")
    clash = db.scalars(select(AiAccount).where(AiAccount.name == value,
                                               AiAccount.deleted_at.is_(None))).first()  # fmt: skip
    if clash is not None and clash.id != account_id:
        raise ConfigError(409, "name_taken", "another AI account already has this name", "name")
    return value


def _check_model(model: str | None) -> str | None:
    if model is None or model == "":
        return None
    if not MODEL_PATTERN.match(model):
        raise ConfigError(422, "invalid_model", "letters, digits and . _ : / - only (≤ 64)",
                          "default_model")  # fmt: skip
    return model


def _check_limits(timeout: int | None, daily: int | None) -> None:
    if timeout is not None and not 5 <= timeout <= 900:
        raise ConfigError(422, "invalid_timeout", "5 to 900 seconds", "timeout_seconds")
    if daily is not None and not 0 <= daily <= MAX_DAILY_LIMIT:
        raise ConfigError(422, "invalid_limit", f"0 to {MAX_DAILY_LIMIT} calls a day",
                          "daily_call_limit")  # fmt: skip


def get(db: Session, account_id: str) -> AiAccount:
    account = db.get(AiAccount, account_id)
    if account is None or account.deleted_at is not None:
        raise ConfigError(404, "not_found", "no such AI account")
    return account


def _credential(db: Session, account: AiAccount) -> Credential | None:
    if account.credential_id is None:
        return None
    row = db.get(Credential, account.credential_id)
    return row if row is not None and row.deleted_at is None else None


# --------------------------------------------------------------------------- NVIDIA terms of use
def usage_approval(db: Session) -> dict[str, Any] | None:
    """The recorded confirmation of the terms of use, or None (then the agent cannot run)."""
    row = db.get(DashboardSetting, USAGE_KEY)
    value = row.value if row is not None and isinstance(row.value, dict) else {}
    return dict(value) if value.get("basis") in USAGE_BASES and value.get("data_handling") is True else None


def check_usage(account: AiAccount, basis: str | None, data_handling: bool | None) -> None:
    """NVIDIA's trial access is for testing and evaluation, not production: enabling needs the operator's own statement."""
    if account.provider == "nvidia" and (basis not in USAGE_BASES or data_handling is not True):
        raise ConfigError(409, "usage_terms_unconfirmed", "confirm NVIDIA's terms of use and data handling first",
                          "enabled")  # fmt: skip


def _put_usage(db: Session, value: dict[str, Any]) -> None:
    row = db.get(DashboardSetting, USAGE_KEY)
    if row is None:
        db.add(DashboardSetting(key=USAGE_KEY, value=value))
    else:
        row.value = value


def end_usage(db: Session, account: AiAccount) -> None:
    """Every way the enabled NVIDIA account stops being enabled ends its confirmation (the audit log keeps it). Called
    before ``enabled`` changes: stopping a spare account never touches the confirmation of the enabled one."""
    if account.provider == "nvidia" and account.enabled:
        _put_usage(db, {})


# --------------------------------------------------------------------------- views
def calls_today(db: Session, account_id: str, now: datetime | None = None) -> int:
    """Real (non-simulated) calls this account made since 00:00 UTC."""
    since = _day_start(now or _now())
    query = (select(func.count(AgentOutput.id))
             .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
             .where(AgentOutput.ai_account_id == account_id, AgentOutput.created_at >= since,
                    AnalysisRun.simulated.is_(False)))  # fmt: skip
    return int(db.scalar(query) or 0)


#: Provider answers that the same request meets again until somebody acts: key rejected, no credit, no access, model
#: unknown or retired. Not a refused answer, a timeout, a rate limit or a 5xx.
PERMANENT_HTTP = (401, 402, 403, 404, 410)
PAUSE_AFTER = 3  # permanent errors in a row (operator decision 2026-12-23)
PAUSE_FOR = timedelta(hours=6)  # then the next scheduled analysis asks the agent once more
_HTTP_ERROR = re.compile(r"Error code: (\d{3})\b")


@dataclass(frozen=True)
class Pause:
    http_status: int
    since: datetime  # the last of the errors
    until: datetime
    reason: str


def pause(db: Session, account: AiAccount, now: datetime | None = None) -> Pause | None:
    """The temporary exclusion of an account whose last ``PAUSE_AFTER`` real calls all failed permanently, or None.

    Derived from the recorded calls on every read, so it needs no restart to end: a change or a test of the account
    starts the count again, and after ``PAUSE_FOR`` the agent takes part once more (another permanent error then renews
    the pause). It sends nothing and changes no vote, weight or quorum."""
    changed = max(t for t in (account.updated_at, account.last_checked_at) if t is not None)
    # The run's own start, never the output's time: older rows of good answers carry a time the model wrote.
    calls = db.execute(select(AgentOutput.status, AgentOutput.error, AnalysisRun.started_at)
                       .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
                       .where(AgentOutput.ai_account_id == account.id, AnalysisRun.started_at > changed,
                              AnalysisRun.simulated.is_(False))
                       .order_by(AnalysisRun.started_at.desc()).limit(PAUSE_AFTER)).all()  # fmt: skip
    found = [_HTTP_ERROR.search(error or "") if status != "ok" else None for status, error, _ in calls]
    codes = [int(m.group(1)) for m in found if m is not None]
    if len(codes) < PAUSE_AFTER or any(code not in PERMANENT_HTTP for code in codes):
        return None
    since = calls[0].started_at
    until = since + PAUSE_FOR
    if (now or _now()) >= until:
        return None
    return Pause(codes[0], since, until, (
        f"paused after {PAUSE_AFTER} permanent errors in a row (last: HTTP {codes[0]}); asked again after "
        f"{until:%Y-%m-%d %H:%M} UTC, or once its account is tested or changed in Settings → AI Providers"))  # fmt: skip


def paused(db: Session, provider: str) -> Pause | None:
    """``pause`` of a provider's enabled account. Only a fifth agent is ever paused."""
    if provider != "nvidia":
        return None
    account = db.scalars(select(AiAccount).where(AiAccount.provider == provider, AiAccount.enabled.is_(True),
                                                 AiAccount.deleted_at.is_(None))).first()  # fmt: skip
    return pause(db, account) if account is not None else None


def last_call(db: Session, account_id: str) -> dict[str, Any] | None:
    """The account's latest real call: what a free test cannot show."""
    row = db.execute(select(AgentOutput.status, AgentOutput.error, AnalysisRun.started_at)
                     .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
                     .where(AgentOutput.ai_account_id == account_id, AnalysisRun.simulated.is_(False))
                     .order_by(AnalysisRun.started_at.desc()).limit(1)).first()  # fmt: skip
    return None if row is None else {"status": row.status, "error": (row.error or "")[:300] or None,
                                     "at": row.started_at.isoformat()}  # fmt: skip


def view(db: Session, account: AiAccount) -> dict[str, Any]:
    cred = _credential(db, account)
    last = db.scalars(select(AiAccountTest).where(AiAccountTest.ai_account_id == account.id)
                      .order_by(AiAccountTest.created_at.desc()).limit(1)).first()  # fmt: skip
    return {
        "id": account.id,
        "provider": account.provider,
        "provider_label": providers.PROVIDERS[account.provider].shown,
        "name": account.name,
        "auth_method": account.auth_method,
        "billing_mode": "api_metered" if account.auth_method == "api_key" else "subscription",
        "enabled": account.enabled,
        "default_model": account.default_model,
        "timeout_seconds": account.timeout_seconds,
        "daily_call_limit": account.daily_call_limit,
        "calls_today": calls_today(db, account.id),
        "key": None if cred is None else {
            "hint": cred.display_hint, "fingerprint": cred.fingerprint,
            "created_at": cred.created_at.isoformat() if cred.created_at else None,
        },
        "status": account.status,
        "status_detail": account.status_detail,
        "last_checked_at": account.last_checked_at.isoformat() if account.last_checked_at else None,
        "last_success_at": account.last_success_at.isoformat() if account.last_success_at else None,
        "last_test": None if last is None else {
            "state": last.state, "detail": last.detail, "latency_ms": last.latency_ms,
            "models": list((last.models or {}).get("ids", [])),
            "at": last.created_at.isoformat() if last.created_at else None,
        },
        "last_call": last_call(db, account.id),
        "usage_approval": usage_approval(db) if account.provider == "nvidia" else None,
        "version": account.version,
        "updated_at": account.updated_at.isoformat() if account.updated_at else None,
    }  # fmt: skip


def list_views(db: Session) -> list[dict[str, Any]]:
    rows = db.scalars(select(AiAccount).where(AiAccount.deleted_at.is_(None))
                      .order_by(AiAccount.provider, AiAccount.name)).all()  # fmt: skip
    return [view(db, row) for row in rows]


# --------------------------------------------------------------------------- commands
def create(db: Session, actor: str, *, provider: str, name: str, default_model: str | None,
           timeout_seconds: int | None, daily_call_limit: int | None) -> AiAccount:  # fmt: skip
    if provider not in providers.PROVIDER_IDS:
        raise ConfigError(422, "invalid_provider", "unknown provider", "provider")
    clean_name = _check_name(db, name)
    # "" = no model yet (chosen later from the free test's list); None = the provider default
    model = (
        None
        if default_model == ""
        else (_check_model(default_model) or providers.PROVIDERS[provider].default_model)
    )
    _check_limits(timeout_seconds, daily_call_limit)
    now = _now()
    account = AiAccount(provider=provider, name=clean_name, auth_method="api_key", enabled=False,
                        default_model=model,
                        # a slow fifth agent must not hold back the entry the other four decided
                        timeout_seconds=timeout_seconds or (60 if provider == "nvidia" else 120),
                        daily_call_limit=10 if daily_call_limit is None else daily_call_limit,
                        status="untested", created_at=now, updated_at=now, updated_by=actor,
                        version=1)  # fmt: skip
    db.add(account)
    db.flush()
    audit.append(db, action="config.ai_account_created", target_type="ai_account",
                 target_id=account.id, actor=actor, summary=f"{provider} account created (disabled)",
                 details={"provider": provider, "name": clean_name, "model": model,
                          "daily_call_limit": account.daily_call_limit})  # fmt: skip
    return account


def update(db: Session, actor: str, account_id: str, *, version: int, changes: dict[str, Any],
           usage_basis: str | None = None, data_handling: bool | None = None) -> AiAccount:  # fmt: skip
    account = get(db, account_id)
    if version != account.version:
        raise ConfigError(409, "version_conflict", "the account changed meanwhile; reload it")
    new: dict[str, Any] = {}
    if "name" in changes and changes["name"] is not None:
        new["name"] = _check_name(db, changes["name"], account.id)
    if "default_model" in changes:
        new["default_model"] = _check_model(changes["default_model"])
    _check_limits(changes.get("timeout_seconds"), changes.get("daily_call_limit"))
    for key in ("timeout_seconds", "daily_call_limit"):
        if changes.get(key) is not None:
            new[key] = int(changes[key])
    if changes.get("enabled") is not None:
        new["enabled"] = bool(changes["enabled"])
        if new["enabled"] and not account.enabled:
            check_usage(account, usage_basis, data_handling)
            _check_can_enable(db, account, new.get("default_model", account.default_model))
        elif new["enabled"] is False:
            end_usage(db, account)
    changed = {k: v for k, v in new.items() if getattr(account, k) != v}
    if account.enabled and new.get("enabled") is not False and "default_model" in changed:
        _check_listed(db, account, changed["default_model"])
    if not changed:
        return account
    for key, value in changed.items():
        setattr(account, key, value)
    account.version += 1
    account.updated_by = actor
    account.updated_at = _now()
    action = ("credential.enabled" if changed.get("enabled") is True else
              "credential.disabled" if changed.get("enabled") is False else
              "config.ai_account_updated")  # fmt: skip
    details: dict[str, Any] = {"changed": changed, "version": account.version}
    if account.provider == "nvidia" and "enabled" in changed:  # each activation is its own confirmation
        details["usage_approval"] = {"basis": usage_basis, "data_handling": True, "terms": NVIDIA_TERMS, "by": actor,
                                     "at": account.updated_at.isoformat()} if changed["enabled"] else {}  # fmt: skip
        _put_usage(db, details["usage_approval"])
    audit.append(db, action=action, target_type="ai_account", target_id=account.id, actor=actor,
                 summary=f"{account.provider} account {account.name}: {', '.join(changed)}", details=details)  # fmt: skip
    return account


def _check_listed(db: Session, account: AiAccount, model: str | None) -> None:
    """NVIDIA's catalogue changes: an enabled account only ever uses a model the last free test listed."""
    if account.provider != "nvidia":
        return
    last = db.scalars(select(AiAccountTest).where(AiAccountTest.ai_account_id == account.id)
                      .order_by(AiAccountTest.created_at.desc()).limit(1)).first()  # fmt: skip
    listed = list((last.models or {}).get("ids", [])) if last is not None else []
    if not listed:
        raise ConfigError(409, "test_required", "NVIDIA did not list its models; run the connection test again", "enabled")  # fmt: skip
    if model not in listed:
        raise ConfigError(409, "model_not_listed", f"NVIDIA does not list {model}; choose a model from the list",
                          "default_model")  # fmt: skip


def _check_can_enable(db: Session, account: AiAccount, model: str | None) -> None:
    if _credential(db, account) is None:
        raise ConfigError(409, "key_missing", "store an API key first", "enabled")
    if not model:
        raise ConfigError(409, "model_missing", "choose a model first (run a test to list them)",
                          "default_model")  # fmt: skip
    state = (account.readiness or {}).get("authenticated", {}).get("state")
    if state not in ("yes", "unverified"):
        raise ConfigError(
            409, "test_required", "run a successful connection test before enabling", "enabled"
        )
    _check_listed(db, account, model)
    other = db.scalars(select(AiAccount).where(
        AiAccount.provider == account.provider, AiAccount.enabled.is_(True),
        AiAccount.deleted_at.is_(None), AiAccount.id != account.id)).first()  # fmt: skip
    if other is not None:
        raise ConfigError(409, "provider_already_enabled",
                          f"disable '{other.name}' first: one enabled account per provider",
                          "enabled")  # fmt: skip


def set_key(
    db: Session, actor: str, account_id: str, api_key: str, store: SecretStore
) -> AiAccount:
    account = get(db, account_id)
    try:
        value = providers.validate_key_shape(account.provider, api_key)
    except providers.KeyShapeError as error:
        raise ConfigError(422, "invalid_key", str(error), "api_key") from None
    now = _now()
    secret = bytearray(value.encode())
    try:  # seal first: a store failure must leave the previous key in place
        sealed = store.seal(secret, kind=KIND, owner_type=OWNER, owner_id=account.id)
    finally:
        for i in range(len(secret)):
            secret[i] = 0
    old = _credential(db, account)
    if old is not None:
        old.deleted_at = now
        db.flush()  # the active (owner, kind) index allows one live row
    row = Credential(**sealed.__dict__, created_by=actor, created_at=now,
                     display_hint=providers.display_hint(value))  # fmt: skip
    db.add(row)
    db.flush()
    account.credential_id = row.id
    account.readiness = None
    account.status, account.status_detail = "untested", None
    account.version += 1
    account.updated_by, account.updated_at = actor, now
    audit.append(db, action="credential.replaced" if old else "credential.created",
                 target_type="ai_account", target_id=account.id, actor=actor, severity="warning",
                 summary=f"{account.provider} API key {'replaced' if old else 'stored'}",
                 details={"kind": KIND, "fingerprint": row.fingerprint,
                          "previous_fingerprint": old.fingerprint if old else None})  # fmt: skip
    return account


def delete_key(db: Session, actor: str, account_id: str) -> AiAccount:
    account = get(db, account_id)
    old = _credential(db, account)
    if old is None:
        raise ConfigError(404, "key_missing", "no key is stored for this account")
    old.deleted_at = _now()
    end_usage(db, account)
    account.credential_id, account.enabled = None, False
    account.readiness, account.status = None, "untested"
    account.version += 1
    account.updated_by, account.updated_at = actor, _now()
    audit.append(db, action="credential.deleted", target_type="ai_account",
                 target_id=account.id, actor=actor, severity="warning",
                 summary=f"{account.provider} API key deleted (account disabled)",
                 details={"kind": KIND, "fingerprint": old.fingerprint})  # fmt: skip
    return account


def delete(db: Session, actor: str, account_id: str) -> None:
    account = get(db, account_id)
    now = _now()
    cred = _credential(db, account)
    if cred is not None:
        cred.deleted_at = now
    end_usage(db, account)
    account.deleted_at, account.enabled, account.credential_id = now, False, None
    account.updated_by, account.updated_at = actor, now
    audit.append(db, action="config.ai_account_deleted", target_type="ai_account",
                 target_id=account.id, actor=actor, severity="warning",
                 summary=f"{account.provider} account {account.name} deleted",
                 details={"fingerprint": cred.fingerprint if cred else None})  # fmt: skip


def sealed_key(db: Session, account: AiAccount) -> SealedSecret:
    """The account's sealed key, to open (``SecretStore.use``) outside the DB session."""
    cred = _credential(db, account)
    if cred is None:
        raise ConfigError(409, "key_missing", "store an API key first", "api_key")
    cred.last_used_at = _now()
    return sealed_of(cred)


def record_test(db: Session, actor: str | None, account: AiAccount,
                result: providers.TestResult) -> AiAccountTest:  # fmt: skip
    now = _now()
    test = AiAccountTest(ai_account_id=account.id, kind="free", state=result.state,
                         detail=result.detail[:255], latency_ms=result.latency_ms,
                         models={"ids": result.models}, created_at=now, created_by=actor)  # fmt: skip
    db.add(test)
    account.readiness = {"authenticated": {"state": result.state, "detail": result.detail[:255],
                                           "checked_at": now.isoformat()}}  # fmt: skip
    account.last_checked_at = now
    account.status = {"yes": "ready", "no": "rejected", "unverified": "unverified"}[result.state]
    account.status_detail = result.detail[:255]
    if result.state == "yes":
        account.last_success_at = now
    if result.state == "no" and account.enabled:
        end_usage(db, account)
        account.enabled = False  # a rejected key never stays selectable
        account.version += 1
    audit.append(db, action="credential.tested", target_type="ai_account",
                 target_id=account.id, actor=actor,
                 severity="warning" if result.state == "no" else "info",
                 summary=f"{account.provider} free test: {result.state}",
                 details={"state": result.state, "latency_ms": result.latency_ms,
                          "models": len(result.models)})  # fmt: skip
    return test

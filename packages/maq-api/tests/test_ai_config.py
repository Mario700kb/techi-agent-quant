"""v03.5.0 AI model registry, AI profiles, prompts and the configuration versioning service.

Synthetic keys only. No test reaches a provider: every SDK entry point (anthropic.Anthropic,
openai.OpenAI, httpx.post, providers.free_test) is replaced by an autouse guard that counts and
refuses calls; tests that need an answer install a capturing fake on top of it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DatabaseError

from maq_api.db.models import AgentOutput, AnalysisRun, ConfigAuditEvent, ConfigVersion
from maq_api.security.audit import verify_chain
from maq_api.services import ai_costs, ai_profiles, ai_registry, api_agents, providers
from maq_api.services import config_versions as cv
from maq_api.services.analysis import _synthetic_snapshot, build_provider_agents
from tests.auth_support import PASSWORD, fresh_code
from tests.factories import research_signal

API = "/api/v1/config"
KEYS = {
    "claude": "sk-ant-" + "test-not-a-real-key-" + "0" * 8,
    "gpt": "sk-" + "test-not-a-real-key-" + "0" * 8,
    "gemini": "AIza" + "test-not-a-real-key-" + "0" * 4,
    "deepseek": "nvapi-" + "test-not-a-real-key-" + "0" * 4,
}
MODELS = {"claude": "claude-opus-5-5", "gpt": "gpt-6.1-terra", "gemini": "gemini-4-hydrogen",
          "deepseek": "deepseek-ai/deepseek-v3.2"}  # fmt: skip
SIGNAL = json.dumps(research_signal())


def _real_sdks() -> dict[str, Any]:
    import anthropic
    import openai

    return {"anthropic": anthropic.Anthropic, "openai": openai.OpenAI}


REAL_SDK = _real_sdks()  # taken at import, before any fixture replaced them


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


def operator_id(client: TestClient) -> str:
    from maq_api.db.models import Operator

    with ctx(client).database.session() as db:
        return str(db.scalars(select(Operator)).one().id)


class Guard:
    """Counts every attempted provider call (all refused unless a test installs a fake)."""

    def __init__(self) -> None:
        self.calls: list[str] = []


@pytest.fixture(autouse=True)
def provider_guard(monkeypatch: pytest.MonkeyPatch) -> Guard:
    import anthropic
    import openai

    guard = Guard()

    def refuse(name: str) -> Callable[..., Any]:
        def call(*_: Any, **__: Any) -> Any:
            guard.calls.append(name)
            raise AssertionError(f"a test tried to reach a provider ({name})")

        return call

    monkeypatch.setattr(anthropic, "Anthropic", refuse("anthropic"))
    monkeypatch.setattr(openai, "OpenAI", refuse("openai"))
    monkeypatch.setattr(httpx, "post", refuse("httpx.post"))
    monkeypatch.setattr(httpx, "get", refuse("httpx.get"))
    monkeypatch.setattr(providers, "free_test", refuse("free_test"))
    return guard


@pytest.fixture
def free_tests(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The free test (models list) replaced: accepted, lists the known models."""
    calls: list[tuple[str, str]] = []

    def fake(provider: str, key: str, **_: Any) -> providers.TestResult:
        calls.append((provider, key))
        return providers.TestResult("yes", "key accepted", 9.5,
                                    [MODELS[provider], "claude-sonnet-5-5"])  # fmt: skip

    monkeypatch.setattr(providers, "free_test", fake)
    return calls


def enable_account(client: TestClient, provider: str, *, limit: int = 48) -> dict[str, Any]:
    body = {"provider": provider, "name": f"{provider} main", "api_key": KEYS[provider],
            "daily_call_limit": limit, "default_model": MODELS[provider], **reauth(client)}  # fmt: skip
    account = client.post(f"{API}/ai-accounts", json=body)
    assert account.status_code == 201, account.text
    on = client.put(f"{API}/ai-accounts/{account.json()['id']}",
                    json={"version": account.json()["version"], "enabled": True})  # fmt: skip
    assert on.status_code == 200 and on.json()["enabled"] is True, on.text
    return dict(on.json())


def model(client: TestClient, key: str) -> dict[str, Any]:
    found = [m for m in client.get(f"{API}/ai-models").json()["models"] if m["key"] == key]
    assert found, key
    return found[0]


def entry_of(view: dict[str, Any]) -> dict[str, Any]:
    fields = set(ai_registry.ModelEntry.model_fields)
    return {k: v for k, v in view.items() if k in fields}


def put_entry(client: TestClient, key: str, **changes: Any) -> Any:
    """Change an entry; ``password``/``code`` go to the request, the rest into the entry."""
    auth = {k: changes.pop(k) for k in ("password", "code") if k in changes}
    view = model(client, key)
    entry = {**entry_of(view), **changes}
    return client.put(f"{API}/ai-models/{key}",
                      json={"entry": entry, "base_version": view["version"], **auth})  # fmt: skip


def profile(name: str = "Scalping test", style: str = "scalping", **changes: Any) -> dict[str, Any]:
    slots = {s: {"enabled": True, "model": "account_default", "prompt": "builtin"}
             for s in ai_profiles.SLOTS}  # fmt: skip
    slots.update(changes.pop("slots", {}))
    return {"name": name, "style": style, "slots": slots, **changes}


def add_spend(client: TestClient, agent: str, model_id: str, cost: float | None, *,
              when: datetime | None = None, tokens: int | None = 1000) -> None:  # fmt: skip
    when = when or datetime.now(UTC)
    with ctx(client).database.session() as db:
        run = AnalysisRun(source_key=f"t-{when.timestamp()}-{agent}-{cost}", source="operator",
                          data_origin="demo", instrument="EURUSD", timeframe="M15", started_at=when,
                          status="completed", mode="research", simulated=False)  # fmt: skip
        run.outputs.append(AgentOutput(agent_id=agent, model=model_id, status="ok", cost_usd=cost,
                                       tokens_in=tokens, tokens_out=tokens, created_at=when))  # fmt: skip
        db.add(run)


# =========================================================================== import / defaults
class TestImport:
    def test_start_up_import_is_today_as_data_and_runs_once(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client()
        with ctx(client).database.session() as db:
            rows = db.scalars(select(ConfigVersion)).all()
            kinds = {r.kind for r in rows}
            assert kinds == {"ai_model", "ai_prompt", "ai_profile", "ai_profile_selection"}
            assert all(r.created_by is None for r in rows)  # the system import, no operator
            events = [e.action for e in db.scalars(select(ConfigAuditEvent))]
            assert events.count("config.versions_imported") == 1
            count = len(rows)
            live = ai_profiles.live(db)
            assert live.key == ai_profiles.IMPORTED_KEY and live.version == 1 and live.is_default
            # prices: every imported entry equals the default table, so nothing changes
            table = ai_costs.prices(db)
            for model_id, (pin, pout) in ai_costs.DEFAULT_PRICES.items():
                assert (table[model_id].input_per_mtok, table[model_id].output_per_mtok) == (
                    pin,
                    pout,
                )
                assert table[model_id].source == "default"
        second = make_client()  # same database: a restart imports nothing
        with ctx(second).database.session() as db:
            assert len(db.scalars(select(ConfigVersion)).all()) == count
            assert [e.action for e in db.scalars(select(ConfigAuditEvent))].count(
                "config.versions_imported"
            ) == 1

    def test_the_shipped_prompt_is_v1_byte_for_byte(self, client: TestClient) -> None:
        with ctx(client).database.session() as db:
            row = cv.get_version(db, ai_profiles.PROMPT_KIND, ai_profiles.SYSTEM_PROMPT_KEY, 1)
            assert row.content["text"] == ai_profiles.shipped_prompt(
                ctx(client).settings.project_root
            )
            assert row.status == "published"

    def test_unpriced_models_stay_unpriced(self, client: TestClient) -> None:
        nvidia = model(client, "deepseek.deepseek-ai_deepseek-v3.2")
        assert nvidia["pricing"] is None and nvidia["effective_price"] is None
        with ctx(client).database.session() as db:
            assert "deepseek-ai/deepseek-v3.2" not in ai_costs.prices(db)  # never guessed


# =========================================================================== versioning service
def _test_validator(content: dict[str, Any], session: Any) -> dict[str, Any]:
    if not isinstance(content.get("value"), int | str):
        raise cv.VersionError(422, "invalid", "value is required", "value")
    return {"value": content["value"]}


cv.register(cv.KindSpec("test_doc", mode="single", validate=_test_validator, label="test"))
cv.register(cv.KindSpec("test_lib", mode="library", validate=_test_validator, label="test library"))


class TestVersioning:
    def test_pending_active_superseded_and_rollback(self, client: TestClient) -> None:
        actor = operator_id(client)
        with ctx(client).database.session() as db:
            v1 = cv.propose(db, actor, "test_doc", "doc", {"value": 1})
            assert v1.status == "pending" and cv.active(db, "test_doc", "doc") is None
            cv.activate(db, actor, "test_doc", "doc", 1)
            cv.propose(db, actor, "test_doc", "doc", {"value": 2}, base_version=1)
            cv.activate(db, actor, "test_doc", "doc", 2)
            assert cv.active_content(db, "test_doc", "doc") == {"value": 2}
            assert cv.get_version(db, "test_doc", "doc", 1).status == "superseded"
            with pytest.raises(cv.VersionError) as stale:
                cv.propose(db, actor, "test_doc", "doc", {"value": 3}, base_version=1)
            assert stale.value.status == 409
            back = cv.rollback(db, actor, "test_doc", "doc", to_version=1)
            assert back.version == 3 and back.status == "active" and back.note == "rollback to v1"
            assert back.content_sha256 == cv.get_version(db, "test_doc", "doc", 1).content_sha256
            with pytest.raises(cv.VersionError):  # the active version already equals v1
                cv.rollback(db, actor, "test_doc", "doc", to_version=1)
            cv.propose(db, actor, "test_doc", "doc", {"value": 4})
            with pytest.raises(cv.VersionError):  # only a previously applied version
                cv.rollback(db, actor, "test_doc", "doc", to_version=4)
            cv.discard(db, actor, "test_doc", "doc", 4)
            assert [h["status"] for h in cv.history(db, "test_doc", "doc")] == [
                "discarded", "active", "superseded", "superseded"]  # fmt: skip
            actions = [e.action for e in db.scalars(select(ConfigAuditEvent).where(
                ConfigAuditEvent.target_type == "test_doc"))]  # fmt: skip
            assert {
                "config.version_proposed",
                "config.version_activated",
                "config.version_rolled_back",
                "config.version_discarded",
            } <= set(actions)
            assert verify_chain(db).ok

    def test_refusals_change_nothing(self, client: TestClient) -> None:
        actor = operator_id(client)
        with ctx(client).database.session() as db:
            for bad, code in (({"value": None}, "invalid"),
                              ({"value": 1, "api_key": "x"}, "secret_field"),
                              ({"value": "sk-" + "a" * 24}, "secret_value")):  # fmt: skip
                with pytest.raises(cv.VersionError) as refused:
                    cv.propose(db, actor, "test_doc", "doc2", bad)
                assert refused.value.code == code and "aaaa" not in refused.value.message
            with pytest.raises(cv.VersionError) as nobody:
                cv.propose(db, None, "test_doc", "doc2", {"value": 1})
            assert nobody.value.status == 403
            with pytest.raises(cv.VersionError) as unknown:
                cv.propose(db, actor, "no_such_kind", "doc2", {"value": 1})
            assert unknown.value.status == 404
            with pytest.raises(cv.VersionError):
                cv.propose(db, actor, "test_doc", "Bad Key", {"value": 1})
            assert cv.latest_version(db, "test_doc", "doc2") == 0

    def test_library_versions_are_published_and_never_repeat(self, client: TestClient) -> None:
        actor = operator_id(client)
        with ctx(client).database.session() as db:
            assert cv.propose(db, actor, "test_lib", "lib", {"value": "a\nb"}).status == "published"
            with pytest.raises(cv.VersionError) as same:
                cv.propose(db, actor, "test_lib", "lib", {"value": "a\nb"})
            assert same.value.code == "unchanged"
            cv.propose(db, actor, "test_lib", "lib", {"value": "a\nc"})
            with pytest.raises(cv.VersionError):
                cv.activate(db, actor, "test_lib", "lib", 2)
            change = cv.diff_versions(db, "test_lib", "lib", 1, 2)["changes"][0]
            assert change["path"] == "value" and "-b" in change["lines"] and "+c" in change["lines"]

    def test_content_never_changes_and_rows_are_never_deleted(self, client: TestClient) -> None:
        actor = operator_id(client)
        with ctx(client).database.session() as db:
            cv.propose(db, actor, "test_doc", "frozen", {"value": 1})
        with (
            pytest.raises(RuntimeError, match="never change"),
            ctx(client).database.session() as db,
        ):
            cv.get_version(db, "test_doc", "frozen", 1).content = {"value": 9}
            db.flush()
        with (
            pytest.raises(RuntimeError, match="never deleted"),
            ctx(client).database.session() as db,
        ):
            db.delete(cv.get_version(db, "test_doc", "frozen", 1))
            db.flush()
        engine = ctx(client).database.engine
        for statement in ("UPDATE config_versions SET content = '{}' WHERE doc_key = 'frozen'",
                          "UPDATE config_versions SET version = 7 WHERE doc_key = 'frozen'",
                          "DELETE FROM config_versions WHERE doc_key = 'frozen'"):  # fmt: skip
            with pytest.raises(DatabaseError, match="never change"), engine.begin() as connection:
                connection.execute(text(statement))
        with engine.begin() as connection:  # only the status moves
            connection.execute(
                text("UPDATE config_versions SET status = 'discarded' WHERE doc_key = 'frozen'")
            )

    def test_routes_list_history_diff_and_need_reauth(self, client: TestClient) -> None:
        kinds = client.get(f"{API}/versions").json()["kinds"]
        assert {k["kind"] for k in kinds} >= {
            "ai_model",
            "ai_profile",
            "ai_prompt",
            "ai_profile_selection",
        }
        refused = client.post(
            f"{API}/versions/ai_profile_selection/live/rollback", json={"to_version": 1}
        )
        assert refused.status_code == 403 and refused.json()["error"] == "reauth_required"
        history = client.get(f"{API}/versions/ai_model/claude.claude-opus-5-5").json()
        assert history["mode"] == "single" and history["versions"][0]["status"] == "active"
        assert client.get(f"{API}/versions/nope/x").status_code == 404
        assert (
            client.get(f"{API}/versions/ai_model/claude.claude-opus-5-5/1").json()["content"][
                "model_id"
            ]
            == "claude-opus-5-5"
        )


# =========================================================================== registry
class TestRegistry:
    def entry(self, **changes: Any) -> dict[str, Any]:
        return {"provider": "gpt", "model_id": "gpt-6.2-test", "display_name": "GPT test",
                "roles": ["analysis:gpt"], "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 4.0},
                **changes}  # fmt: skip

    def test_create_update_and_validation(self, client: TestClient) -> None:
        assert client.post(f"{API}/ai-models", json={"entry": self.entry()}).status_code == 403
        created = client.post(f"{API}/ai-models", json={"entry": self.entry(), **reauth(client)})
        assert created.status_code == 201 and created.json()["status"] == "active"
        assert created.json()["key"] == "gpt.gpt-6.2-test"
        assert client.post(f"{API}/ai-models", json={"entry": self.entry()}).status_code == 409
        changed = put_entry(client, "gpt.gpt-6.2-test", display_name="GPT test 2",
                            budgets={"daily_usd": 2.0, "monthly_usd": 20.0})  # fmt: skip
        assert changed.status_code == 200 and changed.json()["version"] == 2
        view = model(client, "gpt.gpt-6.2-test")
        assert (
            view["budget"]["daily"]["limit_usd"] == 2.0
            and view["effective_price"]["source"] == "registry"
        )
        stale = client.put(
            f"{API}/ai-models/gpt.gpt-6.2-test", json={"entry": self.entry(), "base_version": 1}
        )
        assert stale.status_code == 409
        renamed = client.put(f"{API}/ai-models/gpt.gpt-6.2-test",
                             json={"entry": self.entry(model_id="gpt-other"), "base_version": 2})  # fmt: skip
        assert renamed.status_code == 422 and renamed.json()["error"] == "identity_change"
        for bad in (self.entry(roles=["analysis:claude"]),
                    self.entry(pricing=None, budgets={"daily_usd": 1.0}),  # unknown price: no budget math
                    self.entry(pricing={"input_per_mtok": 1, "output_per_mtok": 1, "verified": True}),
                    self.entry(request={"max_retries": 3}),
                    self.entry(budgets={"daily_usd": 5.0, "monthly_usd": 1.0}),
                    self.entry(research_capable=True, roles=["research_generator"]),  # gpt: no
                    self.entry(provider="nope")):  # fmt: skip
            refused = client.post(f"{API}/ai-models", json={"entry": {**bad, "model_id": "gpt-x1"}})
            assert refused.status_code == 422, bad
        retries = client.post(f"{API}/ai-models", json={"entry": self.entry(model_id="gpt-r1",
                              request={"max_retries": 1})})  # fmt: skip
        assert retries.status_code == 201
        assert "recorded only" in model(client, "gpt.gpt-r1")["retry_note"]

    def test_disabling_an_entry_blocks_the_slot_that_uses_it(self, client: TestClient,
                                                             free_tests: list[Any]) -> None:  # fmt: skip
        enable_account(client, "claude")
        service = ctx(client).analysis
        assert service.selectable_agents()["claude"] is None
        assert put_entry(client, "claude.claude-opus-5-5", enabled=False).status_code == 200
        assert "disabled in AI Models" in str(service.selectable_agents()["claude"])

    def test_research_options_and_export(self, client: TestClient) -> None:
        from maq_api.factory import research_models

        options = {
            o["model_id"]: o
            for o in client.get(f"{API}/ai-models/research-options").json()["options"]
        }
        assert options["claude-opus-5-5"]["preregistrable"] is True
        assert "gpt-6.1-terra" not in options  # not research-capable, no verified price
        export = client.get(f"{API}/ai-models/claude.claude-opus-5-5/research-entry").json()
        assert export["exportable"] is True and "REVIEW REQUIRED" in export["yaml"]
        [body] = yaml.safe_load(export["yaml"])
        assert body["status"] == "unverified"  # promotion stays a reviewed edit of the yaml file
        research_models.ResearchModel.model_validate(body)
        blocked = client.get(f"{API}/ai-models/gpt.gpt-6.1-terra/research-entry").json()
        assert blocked["exportable"] is False and blocked["issues"]
        # a price differing from the reviewed file is not pre-registrable
        put_entry(client, "claude.claude-opus-5-5", pricing={**model(client, "claude.claude-opus-5-5")["pricing"],
                                                            "input_per_mtok": 4.5}, **reauth(client))  # fmt: skip
        options = {
            o["model_id"]: o
            for o in client.get(f"{API}/ai-models/research-options").json()["options"]
        }
        assert options["claude-opus-5-5"]["review_state"] == "price_differs"
        assert options["claude-opus-5-5"]["preregistrable"] is False
        assert research_models.registry().get("claude-opus-5-5").pricing.input_per_mtok == 4.0  # type: ignore[union-attr]


# =========================================================================== budgets
class TestBudgets:
    def test_daily_budget(self, client: TestClient, free_tests: list[Any]) -> None:
        enable_account(client, "claude")
        service = ctx(client).analysis
        assert (
            put_entry(
                client, "claude.claude-opus-5-5", budgets={"daily_usd": 1.0}, **reauth(client)
            ).status_code
            == 200
        )
        add_spend(client, "claude", "claude-opus-5-5", 0.6)
        with ctx(client).database.session() as db:
            assert service.usage_limits(db, ["claude"]) == {}
        add_spend(client, "claude", "claude-opus-5-5", 0.5)
        add_spend(client, "gpt", "claude-opus-5-5", 9.0)  # another slot's spend never counts
        add_spend(
            client,
            "claude",
            "claude-opus-5-5",
            9.0,
            when=datetime.now(UTC) - timedelta(days=1, hours=1),
        )
        with ctx(client).database.session() as db:
            reason = service.usage_limits(db, ["claude"])["claude"]
        assert "daily budget reached for claude-opus-5-5 (1.1000 of 1.00 USD today, UTC)" in reason
        assert "daily budget reached" in str(service.selectable_agents()["claude"])
        view = model(client, "claude.claude-opus-5-5")
        assert (
            view["budget"]["daily"]["spent_usd"] == 1.1
            and view["budget"]["daily"]["reached"] is True
        )

    def test_monthly_budget(self, client: TestClient, free_tests: list[Any]) -> None:
        enable_account(client, "claude")
        service = ctx(client).analysis
        put_entry(client, "claude.claude-opus-5-5", budgets={"monthly_usd": 5.0}, **reauth(client))
        month = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=1, microsecond=0)
        add_spend(client, "claude", "claude-opus-5-5", 5.0, when=month)
        add_spend(
            client, "claude", "claude-opus-5-5", 50.0, when=month - timedelta(days=2)
        )  # last month
        with ctx(client).database.session() as db:
            reason = service.usage_limits(db, ["claude"])["claude"]
        assert (
            "monthly budget reached for claude-opus-5-5 (5.0000 of 5.00 USD this month, UTC)"
            in reason
        )

    def test_a_call_without_a_cost_estimate_makes_the_budget_uncheckable(
        self, client: TestClient, free_tests: list[Any]
    ) -> None:
        enable_account(client, "gpt")
        put_entry(client, "gpt.gpt-6.1-terra", budgets={"daily_usd": 10.0}, **reauth(client))
        add_spend(client, "gpt", "gpt-6.1-terra", None, tokens=500)  # billed tokens, no estimate
        with ctx(client).database.session() as db:
            reason = ctx(client).analysis.usage_limits(db, ["gpt"])["gpt"]
        assert "no cost estimate" in reason and "refused" in reason

    def test_unknown_price_is_refused_for_budget_math(self, client: TestClient) -> None:
        refused = put_entry(client, "deepseek.deepseek-ai_deepseek-v3.2", budgets={"daily_usd": 1.0},
                            **reauth(client))  # fmt: skip
        assert refused.status_code == 422 and "needs a price" in refused.json()["message"]
        with ctx(client).database.session() as db:  # and at run time, if a price ever goes missing
            entry = ai_registry.ModelEntry.model_validate({
                "provider": "deepseek", "model_id": "deepseek-ai/deepseek-v3.2", "display_name": "x",
                "pricing": {"input_per_mtok": 1, "output_per_mtok": 1}, "budgets": {"daily_usd": 1.0}})  # fmt: skip
            assert ai_registry.budget_state(db, entry)["daily"]["limit_usd"] == 1.0

    def test_call_limits_still_apply_and_are_not_changed(self, client: TestClient,
                                                         free_tests: list[Any]) -> None:  # fmt: skip
        account = enable_account(client, "claude", limit=48)
        put_entry(client, "claude.claude-opus-5-5", budgets={"daily_usd": 100.0}, **reauth(client))
        with ctx(client).database.session() as db:
            assert ctx(client).analysis.usage_limits(db, ["claude"]) == {}
        assert client.get(f"{API}/ai-accounts/{account['id']}").json()["daily_call_limit"] == 48


# =========================================================================== byte-identical requests
class Capture:
    def __init__(self) -> None:
        self.bodies: dict[str, Any] = {}

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import anthropic
        import httpx2
        import openai

        real_anthropic, real_openai = REAL_SDK["anthropic"], REAL_SDK["openai"]

        def claude_handler(request: httpx2.Request) -> httpx2.Response:
            self.bodies["claude"] = json.loads(request.content)
            return httpx2.Response(200, json={
                "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": SIGNAL}], "stop_reason": "end_turn",
                "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5}})  # fmt: skip

        def openai_handler(request: httpx2.Request) -> httpx2.Response:
            agent = (
                "deepseek"
                if "nvidia" in request.url.host or "deepseek" in request.url.host
                else "gpt"
            )
            self.bodies[agent] = {"url": str(request.url), "body": json.loads(request.content)}
            return httpx2.Response(200, json={
                "id": "c1", "object": "chat.completion", "created": 0, "model": "m",
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": SIGNAL}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})  # fmt: skip

        def claude(**kwargs: Any) -> Any:
            assert kwargs["max_retries"] == 0
            return real_anthropic(
                **kwargs, http_client=httpx2.Client(transport=httpx2.MockTransport(claude_handler))
            )

        def gpt(**kwargs: Any) -> Any:
            assert kwargs["max_retries"] == 0
            return real_openai(
                **kwargs, http_client=httpx2.Client(transport=httpx2.MockTransport(openai_handler))
            )

        def gemini_post(url: str, **kwargs: Any) -> httpx.Response:
            self.bodies["gemini"] = {
                "url": url,
                "json": kwargs["json"],
                "timeout": kwargs["timeout"],
            }
            return httpx.Response(200, json={
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": SIGNAL}]}}],
                "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1}})  # fmt: skip

        monkeypatch.setattr(anthropic, "Anthropic", claude)
        monkeypatch.setattr(openai, "OpenAI", gpt)
        monkeypatch.setattr(httpx, "post", gemini_post)


@pytest.fixture
def capture(monkeypatch: pytest.MonkeyPatch) -> Capture:
    found = Capture()
    found.install(monkeypatch)
    return found


AGENTS = ["gpt", "claude", "gemini", "deepseek"]


def _bodies(client: TestClient, capture: Capture) -> dict[str, Any]:
    service = ctx(client).analysis
    capture.bodies.clear()
    agents = service._default_factory("research", AGENTS)
    assert capture.bodies == {}  # building the agents calls nothing
    snapshot = _synthetic_snapshot("EURUSD", "M15")
    for agent in agents:
        agent.generate_signal(snapshot)
    return dict(capture.bodies)


def _legacy_bodies(client: TestClient, capture: Capture) -> dict[str, Any]:
    """What the code before v03.5.0 sent: each enabled account's model, timeout and key,
    the shipped prompt, ``build_provider_agents`` without any profile input."""
    service = ctx(client).analysis
    with ctx(client).database.session() as db:
        accounts = service.enabled_accounts(db)
        facts = {
            n: (a.id, a.provider, a.default_model, a.timeout_seconds) for n, a in accounts.items()
        }
    resolved = {
        n: api_agents.ResolvedAccount(i, p, m, t, KEYS[n]) for n, (i, p, m, t) in facts.items()
    }
    capture.bodies.clear()
    agents = build_provider_agents(service._config(), AGENTS, service.project_root,
                                   timeouts=service.provider_timeouts(), accounts=resolved)  # fmt: skip
    snapshot = _synthetic_snapshot("EURUSD", "M15")
    for agent in agents:
        agent.generate_signal(snapshot)
    return dict(capture.bodies)


class TestByteIdenticalRequests:
    @pytest.fixture
    def accounts(self, client: TestClient, free_tests: list[Any]) -> TestClient:
        for provider in AGENTS:
            enable_account(client, provider)
        return client

    def test_the_imported_profile_sends_exactly_todays_bodies(self, accounts: TestClient,
                                                              capture: Capture) -> None:  # fmt: skip
        client = accounts
        now, before = _bodies(client, capture), _legacy_bodies(client, capture)
        assert set(now) == set(AGENTS)
        for agent in AGENTS:  # byte for byte (canonical JSON of the request body)
            assert json.dumps(now[agent], sort_keys=True) == json.dumps(
                before[agent], sort_keys=True
            ), agent
        from maq_api.services.analysis import legacy

        root = ctx(client).analysis.project_root
        loader, builder = (
            legacy("agents.prompt_loader", root),
            legacy("agents.prompt_builder", root),
        )
        prompt = builder.build_prompt(
            _synthetic_snapshot("EURUSD", "M15"), loader.load_output_schema()
        )
        assert now["claude"] == {"model": "claude-opus-5-5", "max_tokens": api_agents.CLAUDE_MAX_TOKENS,
                                 "system": loader.load_system_prompt(),
                                 "messages": [{"role": "user", "content": prompt}]}  # fmt: skip
        assert now["gpt"]["body"] == {"model": "gpt-6.1-terra", "stream": False, "messages": [
            {"role": "system", "content": loader.load_system_prompt()}, {"role": "user", "content": prompt}]}  # fmt: skip
        assert now["gemini"]["json"]["systemInstruction"] == {
            "parts": [{"text": loader.load_system_prompt()}]
        }
        assert now["deepseek"]["url"].startswith("https://integrate.api.nvidia.com/v1")
        assert now["deepseek"]["body"]["model"] == "deepseek-ai/deepseek-v3.2"

    def test_a_profile_pinning_prompt_v1_is_byte_identical_too(self, accounts: TestClient,
                                                                capture: Capture) -> None:  # fmt: skip
        client = accounts
        before = _bodies(client, capture)
        pinned = {s: {"enabled": True, "model": "account_default",
                      "prompt": {"key": "analysis-system", "version": 1}} for s in AGENTS}  # fmt: skip
        saved = client.post(f"{API}/ai-profiles/pinned", json={"profile": profile("Pinned", "custom", slots=pinned),
                                                               **reauth(client)})  # fmt: skip
        assert saved.status_code == 201
        assert (
            client.post(
                f"{API}/ai-profiles/pinned/activate", json={"version": 1, "confirm": True}
            ).status_code
            == 200
        )
        after = _bodies(client, capture)
        assert json.dumps(after, sort_keys=True) == json.dumps(before, sort_keys=True)

    def test_a_selected_registry_model_changes_only_the_model(self, accounts: TestClient,
                                                              capture: Capture) -> None:  # fmt: skip
        client = accounts
        before = _bodies(client, capture)
        body = profile(
            "Sonnet",
            "custom",
            slots={"claude": {"enabled": True, "model": "claude.claude-sonnet-5-5"}},
        )
        assert (
            client.post(
                f"{API}/ai-profiles/sonnet", json={"profile": body, **reauth(client)}
            ).status_code
            == 201
        )
        assert (
            client.post(
                f"{API}/ai-profiles/sonnet/activate", json={"version": 1, "confirm": True}
            ).status_code
            == 200
        )
        after = _bodies(client, capture)
        assert after["claude"] == {**before["claude"], "model": "claude-sonnet-5-5"}
        for agent in ("gpt", "gemini", "deepseek"):
            assert after[agent] == before[agent]


# =========================================================================== profiles
class TestProfiles:
    def test_activation_needs_confirmation_and_rolls_back(self, client: TestClient,
                                                          free_tests: list[Any]) -> None:  # fmt: skip
        enable_account(client, "gemini")
        body = profile(slots={"gemini": {"enabled": False}},
                       fusion={"min_agreeing_agents": 3, "weights": {"gpt": 0.4, "claude": 0.2,
                                                                      "gemini": 0.2, "deepseek": 0.2}},
                       scheduler={"schedule_profile": "mt5", "mode": "scalping", "settings": {"interval_minutes": 5}},
                       context={"expiration_minutes": 30})  # fmt: skip
        saved = client.post(f"{API}/ai-profiles/scalping", json={"profile": body, **reauth(client)})
        assert saved.status_code == 201 and saved.json()["status"] == "published"
        overview = client.get(f"{API}/ai-profiles").json()
        assert overview["live"]["key"] == "current-imported"  # saving is not activating
        unconfirmed = client.post(f"{API}/ai-profiles/scalping/activate", json={"version": 1})
        assert (
            unconfirmed.status_code == 422
            and unconfirmed.json()["error"] == "confirmation_required"
        )
        on = client.post(
            f"{API}/ai-profiles/scalping/activate", json={"version": 1, "confirm": True}
        )
        assert on.status_code == 200 and on.json()["version"] == 2
        live = client.get(f"{API}/ai-profiles").json()["live"]
        assert live["key"] == "scalping" and live["is_default"] is False
        assert live["scheduler"]["mode"] == "scalping" and live["context_expiration_minutes"] == 30
        assert "switched off in the active AI profile" in str(
            ctx(client).analysis.selectable_agents()["gemini"]
        )
        with ctx(client).database.session() as db:
            plan = ai_profiles.live(db)
            assert plan.enabled_agents() == ["gpt", "claude", "deepseek"]
            assert plan.fusion_patch == {"voting": {"default_weights": {"gpt": 0.4, "claude": 0.2, "gemini": 0.2,
                                                                        "deepseek": 0.2}},
                                         "quorum": {"min_agreeing_agents": 3}}  # fmt: skip
        no_confirm = client.post(
            f"{API}/versions/ai_profile_selection/live/rollback", json={"to_version": 1}
        )
        assert no_confirm.status_code == 422
        back = client.post(
            f"{API}/versions/ai_profile_selection/live/rollback",
            json={"to_version": 1, "confirm": True},
        )
        assert back.status_code == 200 and back.json()["version"] == 3
        assert client.get(f"{API}/ai-profiles").json()["live"]["key"] == "current-imported"
        assert ctx(client).analysis.selectable_agents()["gemini"] is None
        diff = client.get(
            f"{API}/versions/ai_profile_selection/live/diff", params={"a": 2, "b": 3}
        ).json()
        assert {c["path"] for c in diff["changes"]} == {"profile"}

    def test_fusion_overrides_are_merged_and_validated(self, client: TestClient) -> None:
        cfg = ctx(client).analysis
        from maq_api.services.analysis import legacy

        base = legacy("tools.config_loader", cfg.project_root).load_yaml(
            cfg.monitor.settings.config_dir / "fusion_config.yaml"
        )
        merged = ai_profiles.merged_fusion(base, {"quorum": {"min_agreeing_agents": 3}})
        assert merged["quorum"] == {
            "normalize_by_configured_models": True,
            "min_agreeing_agents": 3,
        }
        assert merged["voting"] == base["voting"] and base["quorum"]["min_agreeing_agents"] == 2

    @pytest.mark.parametrize("bad", [
        {"fusion": {"min_agreeing_agents": 1}},  # below the operator decision (2)
        {"fusion": {"regime_min_agreement_ratio": 0.5}},  # below 0.66
        {"fusion": {"thresholds": {"strong_buy": 0.3, "buy": 0.4, "sell": -0.35, "strong_sell": -0.5}}},
        {"risk": {"trade_level": {"per_trade_risk": 0.5}}},  # risk is not part of a profile
        {"locks": {"broker_writes_locked": False}},
        {"daily_call_limit": 1000},
        {"slots": {"gpt": {"model": "claude.claude-opus-5-5"}}},  # wrong provider for the slot
        {"slots": {"gpt": {"model": "gpt.unknown"}}},
        {"slots": {"gpt": {"prompt": {"key": "analysis-system", "version": 9}}}},
        {"style": "imported"},
    ])  # fmt: skip
    def test_refused_profiles(self, client: TestClient, bad: dict[str, Any]) -> None:
        slots = bad.pop("slots", {})
        body = profile(**bad, slots={s: {"enabled": True, **v} for s, v in slots.items()})
        refused = client.post(f"{API}/ai-profiles/bad", json={"profile": body, **reauth(client)})
        assert refused.status_code in (404, 422), refused.text
        assert client.get(f"{API}/versions/ai_profile/bad").json()["versions"] == []

    def test_a_disabled_model_cannot_go_live(self, client: TestClient) -> None:
        body = profile(slots={"claude": {"enabled": True, "model": "claude.claude-sonnet-5-5"}})
        assert (
            client.post(
                f"{API}/ai-profiles/sonnet", json={"profile": body, **reauth(client)}
            ).status_code
            == 201
        )
        assert put_entry(client, "claude.claude-sonnet-5-5", enabled=False).status_code == 200
        refused = client.post(
            f"{API}/ai-profiles/sonnet/activate", json={"version": 1, "confirm": True}
        )
        assert refused.status_code == 409 and refused.json()["error"] == "model_disabled"

    def test_prompt_versions(self, client: TestClient) -> None:
        saved = client.post(f"{API}/ai-prompts/analysis-system", json={"text": "You are careful.\nAnswer JSON.",
                                                                       "base_version": 1, **reauth(client)})  # fmt: skip
        assert saved.status_code == 201 and saved.json()["version"] == 2
        prompts = client.get(f"{API}/ai-profiles").json()["prompts"][0]["versions_list"]
        assert [p["origin"] for p in prompts] == [
            "imported: agents/prompts/system_prompt.md",
            "operator",
        ]
        assert (
            client.post(
                f"{API}/ai-prompts/analysis-system", json={"text": "x", "base_version": 1}
            ).status_code
            == 409
        )


# =========================================================================== tests / secrets / no calls
class TestConnectionTest:
    def test_free_test_uses_the_account_key_and_sends_no_prompt(self, client: TestClient, free_tests: list[Any],
                                                                provider_guard: Guard) -> None:  # fmt: skip
        no_account = client.post(
            f"{API}/ai-models/claude.claude-opus-5-5/test", json=reauth(client)
        ).json()
        assert no_account["state"] == "unverified" and "nothing was checked" in no_account["detail"]
        assert free_tests == []
        enable_account(client, "claude")
        before = len(free_tests)
        result = client.post(f"{API}/ai-models/claude.claude-opus-5-5/test", json={})
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["model_accessible"]["state"] == "yes" and body["prompt_sent"] is False
        assert body["cost_usd"] == 0.0 and len(free_tests) == before + 1
        assert KEYS["claude"] not in result.text and "test-not-a-real-key" not in result.text
        assert (
            model(client, "claude.claude-opus-5-5")["last_test"]["model_accessible"]["state"]
            == "yes"
        )
        absent = client.post(f"{API}/ai-models/claude.claude-fable-5-2/test", json={}).json()
        assert absent["model_accessible"]["state"] == "no"  # the list does not name it
        assert provider_guard.calls == []

    def test_a_billed_test_needs_every_gate(self, make_client: Callable[..., TestClient],
                                            free_tests: list[Any], monkeypatch: pytest.MonkeyPatch,
                                            provider_guard: Guard) -> None:  # fmt: skip
        from maq_api.routes import ai_config

        probes: list[str] = []
        monkeypatch.setattr(ai_config, "paid_probe", lambda entry, key, base, timeout: (
            probes.append(entry.model_id) or {"state": "yes", "detail": "mock", "usage": None}))  # fmt: skip
        off = make_client()  # paid analysis off on the server
        enable_account(off, "claude")
        url = f"{API}/ai-models/claude.claude-opus-5-5/test"
        assert (
            off.post(url, json={"paid": True, **reauth(off)}).status_code == 422
        )  # no confirm_paid
        window = off.post(
            url, json={"paid": True, "confirm_paid": True}
        )  # reauth window: not enough
        assert window.status_code == 403
        gated = off.post(url, json={"paid": True, "confirm_paid": True, **reauth(off)})
        assert gated.status_code == 409 and gated.json()["error"] == "paid_disabled"
        assert probes == []
        on = make_client(paid_analysis_enabled=True)  # same database: the account is enabled
        ok = on.post(url, json={"paid": True, "confirm_paid": True, **reauth(on)})
        assert (
            ok.status_code == 200 and ok.json()["kind"] == "paid" and probes == ["claude-opus-5-5"]
        )
        with ctx(on).database.session() as db:
            event = db.scalars(select(ConfigAuditEvent).where(ConfigAuditEvent.action == "config.ai_model_tested")
                               .order_by(ConfigAuditEvent.id.desc())).first()  # fmt: skip
            assert event is not None and event.details["paid"] is True
        assert provider_guard.calls == []

    def test_secrets_never_enter_a_document_or_a_response(self, client: TestClient,
                                                          free_tests: list[Any]) -> None:  # fmt: skip
        enable_account(client, "claude")
        entry = {"provider": "claude", "model_id": "claude-x", "display_name": "x"}
        for bad in (
            {**entry, "api_key": KEYS["claude"]},
            {**entry, "notes": f"key {KEYS['claude']}"},
        ):
            refused = client.post(f"{API}/ai-models", json={"entry": bad, **reauth(client)})
            assert refused.status_code == 422 and "test-not-a-real-key" not in refused.text
        profile_bad = client.post(
            f"{API}/ai-profiles/x", json={"profile": {**profile(), "description": KEYS["gpt"]}}
        )
        assert profile_bad.status_code == 422 and "test-not-a-real-key" not in profile_bad.text
        for path in (
            "ai-models",
            "ai-profiles",
            "versions",
            "versions/ai_model/claude.claude-opus-5-5",
        ):
            assert "test-not-a-real-key" not in client.get(f"{API}/{path}").text
        with ctx(client).database.session() as db:
            dumped = json.dumps([r.content for r in db.scalars(select(ConfigVersion))])
            audit_dump = json.dumps(
                [[e.summary, e.details] for e in db.scalars(select(ConfigAuditEvent))]
            )
        assert "test-not-a-real-key" not in dumped and "test-not-a-real-key" not in audit_dump

    def test_every_new_route_is_classified(self, client: TestClient) -> None:
        from maq_api.app import ALLOWED_WRITE_ROUTES
        from maq_api.permissions import ROUTE_PERMISSIONS

        for route in client.app.routes:  # type: ignore[attr-defined]
            path = getattr(route, "path", "")
            if "/config/ai-models" in path or "/config/ai-profiles" in path or "/config/ai-prompts" in path \
                    or "/config/versions" in path:  # fmt: skip
                for method in route.methods:  # type: ignore[attr-defined]
                    assert (method, path) in ROUTE_PERMISSIONS, (method, path)
                    if method != "GET":
                        assert (method, path) in ALLOWED_WRITE_ROUTES, (method, path)


class TestRunProvenance:
    def wait(self, client: TestClient, request_id: str) -> dict[str, Any]:
        import time

        for _ in range(250):
            body = client.get(f"/api/v1/analysis/requests/{request_id}").json()
            if body["state"] not in ("queued", "running"):
                return dict(body)
            time.sleep(0.02)
        raise AssertionError(body)

    def run(self, client: TestClient) -> dict[str, Any]:
        created = client.post("/api/v1/analysis/requests", json={
            "instrument": "EURUSD", "timeframe": "M15", "mode": "offline_simulation",
            "agents": ["gpt", "claude", "deepseek"]})  # fmt: skip
        assert created.status_code in (200, 201, 202), created.text
        done = self.wait(client, created.json()["id"])
        return dict(client.get(f"/api/v1/analysis-runs/{done['run_id']}").json())

    def test_a_run_records_its_profile_and_applies_its_fusion_overrides(
        self, client: TestClient
    ) -> None:
        default = self.run(client)
        assert default["provenance"]["ai_profile"]["key"] == "current-imported"
        assert default["provenance"]["ai_profile"]["fusion_patch"] is None
        body = profile("Strict", "intraday", fusion={"thresholds": {"strong_buy": 0.9, "buy": 0.8,
                                                                   "sell": -0.8, "strong_sell": -0.9}})  # fmt: skip
        assert (
            client.post(
                f"{API}/ai-profiles/strict", json={"profile": body, **reauth(client)}
            ).status_code
            == 201
        )
        assert (
            client.post(
                f"{API}/ai-profiles/strict/activate", json={"version": 1, "confirm": True}
            ).status_code
            == 200
        )
        strict = self.run(client)
        assert strict["provenance"]["ai_profile"]["key"] == "strict"
        assert strict["provenance"]["ai_profile"]["slots"]["gpt"]["prompt_ref"] is None
        assert default["fusion"]["details"]["thresholds"]["buy"] == 0.35  # fusion_config.yaml
        assert strict["fusion"]["details"]["thresholds"] == {"strong_buy": 0.9, "buy": 0.8, "sell": -0.8,
                                                             "strong_sell": -0.9}  # fmt: skip

"""Settings → AI Providers (ADR-0018, plan F3): UI-managed AI accounts and API keys.

Synthetic keys only (deliberately low-entropy and too short to look real). No test sends a
request to a provider: the free test is replaced, and the SDK tests use a mock transport.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import AiAccount, AiAccountTest, ConfigAuditEvent, Credential
from maq_api.security.audit import verify_chain
from maq_api.services import providers
from tests.auth_support import PASSWORD, fresh_code

API = "/api/v1"
ACCOUNTS = f"{API}/config/ai-accounts"
CLAUDE_KEY = "sk-ant-" + "test-not-a-real-key-" + "0" * 8
OTHER_CLAUDE_KEY = "sk-ant-" + "test-not-a-real-key-" + "1" * 8
GEMINI_KEY = "AIza" + "test-not-a-real-key-" + "0" * 4
NVIDIA_KEY = "nvapi-" + "test-not-a-real-key-" + "0" * 4
MODELS = ["claude-opus-5-5", "claude-sonnet-5-5"]


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


class Calls(list[tuple[str, str]]):
    outcome: dict[str, str]


@pytest.fixture
def tests_run(monkeypatch: pytest.MonkeyPatch) -> Calls:
    """Replace the free test; record (provider, key) of each call. Default: accepted."""
    calls = Calls()
    outcome = {"state": "yes"}

    def fake(provider: str, key: str, **_: Any) -> providers.TestResult:
        calls.append((provider, key))
        detail = {"yes": "key accepted", "no": "key rejected by the provider (HTTP 401)",
                  "unverified": "the provider is not reachable"}[outcome["state"]]  # fmt: skip
        return providers.TestResult(outcome["state"], detail, 12.5,
                                    MODELS if outcome["state"] == "yes" else [])  # fmt: skip

    monkeypatch.setattr(providers, "free_test", fake)
    calls.outcome = outcome
    return calls


def create(client: TestClient, key: str | None = CLAUDE_KEY, **fields: Any) -> httpx.Response:
    body = {"provider": "claude", "name": "Claude main", **fields, **reauth(client)}
    if key is not None:
        body["api_key"] = key
    return client.post(ACCOUNTS, json=body)


def audit_rows(client: TestClient) -> list[ConfigAuditEvent]:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        rows = db.scalars(select(ConfigAuditEvent).order_by(ConfigAuditEvent.id)).all()
        db.expunge_all()
        return list(rows)


# --------------------------------------------------------------------------- providers module
class TestProviders:
    def test_key_shape(self) -> None:
        assert providers.validate_key_shape("claude", f"  {CLAUDE_KEY}\n") == CLAUDE_KEY
        for provider, bad in [("claude", "sk-short"), ("claude", GEMINI_KEY),

                              ("claude", CLAUDE_KEY[:12] + " " + CLAUDE_KEY[12:]),
                              ("nope", CLAUDE_KEY)]:  # fmt: skip
            with pytest.raises(providers.KeyShapeError) as error:
                providers.validate_key_shape(provider, bad)
            assert bad.strip() not in str(error.value) and "test-not" not in str(error.value)

    def test_gemini_accepts_any_key_format(self) -> None:
        """Google issues keys that do not start with AIza; the free test decides."""
        other = "AQ." + "test-not-a-real-key-" + "0" * 8
        assert providers.validate_key_shape("gemini", other) == other
        with pytest.raises(providers.KeyShapeError):
            providers.validate_key_shape("gemini", "short")

    def test_hint_shows_only_the_last_four(self) -> None:
        assert providers.display_hint(CLAUDE_KEY) == "…0000"

    def test_anthropic_via_the_sdk(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import anthropic
        import httpx2  # the Anthropic SDK's HTTP client

        seen: list[httpx2.Request] = []
        status = {"code": 200}

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(request)
            if status["code"] != 200:
                return httpx2.Response(status["code"], json={"type": "error", "error": {
                    "type": "authentication_error", "message": "invalid x-api-key"}})  # fmt: skip
            return httpx2.Response(200, json={"data": [
                {"id": m, "type": "model", "display_name": m, "created_at": "2026-01-01T00:00:00Z"}
                for m in MODELS], "has_more": False, "first_id": MODELS[0], "last_id": MODELS[-1]})  # fmt: skip

        real = anthropic.Anthropic

        def client(**kwargs: Any) -> Any:
            assert kwargs["max_retries"] == 0  # one request, then a result
            return real(
                **kwargs, http_client=httpx2.Client(transport=httpx2.MockTransport(handler))
            )

        monkeypatch.setattr(anthropic, "Anthropic", client)
        ok = providers.free_test("claude", CLAUDE_KEY)
        assert ok.state == "yes" and ok.models == sorted(MODELS) and ok.latency_ms is not None
        assert seen[-1].method == "GET" and seen[-1].url.path == "/v1/models"  # no prompt
        status["code"] = 401
        rejected = providers.free_test("claude", CLAUDE_KEY)
        assert rejected.state == "no" and "401" in rejected.detail
        assert len(seen) == 2  # no retry
        status["code"] = 529
        assert providers.free_test("claude", CLAUDE_KEY).state == "unverified"
        status["code"] = 400  # e.g. a billing problem: the provider's reason is shown
        billing = providers.free_test("claude", CLAUDE_KEY)
        assert billing.state == "unverified" and "HTTP 400" in billing.detail
        assert "authentication_error: invalid x-api-key" in billing.detail
        assert CLAUDE_KEY not in json.dumps([rejected.detail, ok.detail])

    def test_gemini_rest(self, monkeypatch: pytest.MonkeyPatch) -> None:
        answers: list[httpx.Response] = []

        def fake_get(url: str, **kwargs: Any) -> httpx.Response:
            assert kwargs["headers"] == {"x-goog-api-key": GEMINI_KEY}  # header, never the URL
            assert GEMINI_KEY not in url
            return answers.pop(0)

        monkeypatch.setattr(httpx, "get", fake_get)
        answers.append(httpx.Response(200, json={"models": [
            {"name": "models/gemini-3-pro", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/text-embedding", "supportedGenerationMethods": ["embedContent"]}]}))  # fmt: skip
        result = providers.free_test("gemini", GEMINI_KEY)
        assert result.state == "yes" and result.models == ["gemini-3-pro"]
        answers.append(httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT"}}))
        assert providers.free_test("gemini", GEMINI_KEY).state == "no"

    def test_a_deepseek_api_key_uses_the_official_endpoint(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[str | None] = []

        def fake(key: str, timeout: float, *, base_url: str | None = None) -> list[str]:
            seen.append(base_url)
            return ["deepseek-chat", "deepseek-reasoner"]

        monkeypatch.setattr(providers, "_test_openai", fake)
        direct = "sk-" + "test-not-a-real-key-" + "0" * 8
        assert providers.validate_key_shape("deepseek", direct) == direct
        result = providers.free_test("deepseek", direct, deepseek_base_url="https://nvidia.invalid")
        assert result.state == "yes" and seen == [providers.DEEPSEEK_API_URL]
        nvidia = providers.free_test(
            "deepseek", NVIDIA_KEY, deepseek_base_url="https://nvidia.invalid"
        )
        assert nvidia.state == "unverified" and seen[-1] == "https://nvidia.invalid"

    def test_nvidia_listing_stays_unverified(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(providers, "_test_openai", lambda *a, **k: ["deepseek-ai/x"])
        result = providers.free_test("deepseek", NVIDIA_KEY, deepseek_base_url="https://x.invalid")
        assert result.state == "unverified" and result.models == ["deepseek-ai/x"]

    def test_network_failures_are_unverified_never_raised(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*_: Any, **__: Any) -> Any:
            raise httpx.ConnectTimeout(f"timed out for {GEMINI_KEY}")

        monkeypatch.setattr(httpx, "get", boom)
        result = providers.free_test("gemini", GEMINI_KEY)
        assert result.state == "unverified" and GEMINI_KEY not in result.detail


# --------------------------------------------------------------------------- routes
class TestReauth:
    def test_every_write_needs_password_and_totp(self, client: TestClient,
                                                 tests_run: Calls) -> None:  # fmt: skip
        bad = {"provider": "claude", "name": "x", "api_key": CLAUDE_KEY,
               "password": "wrong-password-value", "code": "000000"}  # fmt: skip
        assert client.post(ACCOUNTS, json=bad).status_code == 401
        missing = client.post(ACCOUNTS, json={"provider": "claude", "name": "x"})
        assert missing.status_code == 403 and missing.json() == {"error": "reauth_required"}
        created = create(client).json()
        account = f"{ACCOUNTS}/{created['id']}"
        wrong = {"password": PASSWORD, "code": "000000"}
        for method, url, extra in [
            ("put", account, {"version": created["version"], "daily_call_limit": 3}),
            ("put", f"{account}/key", {"api_key": OTHER_CLAUDE_KEY}),
            ("post", f"{account}/test", {}),
            ("post", f"{account}/key/delete", {}),
            ("post", f"{account}/delete", {}),
        ]:
            response = getattr(client, method)(url, json={**extra, **wrong})
            assert response.status_code == 401, (url, response.text)
            assert response.json() == {"error": "invalid_credentials"}
        with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            row = db.scalars(select(AiAccount)).one()
            assert row.version == created["version"] and row.deleted_at is None
            assert row.daily_call_limit == 10 and row.credential_id is not None

    def test_one_check_opens_a_fixed_five_minute_window_in_this_session_only(
        self, client: TestClient, make_client: Any, tests_run: Calls
    ) -> None:
        from datetime import timedelta

        from maq_api.db.models import OperatorSession

        created = create(client).json()  # password + TOTP: opens the window
        url = f"{ACCOUNTS}/{created['id']}"
        listing = client.get(ACCOUNTS).json()
        assert listing["reauth_expires_at"] is not None and listing["reauth_window_seconds"] == 300
        quick = client.put(url, json={"version": created["version"], "daily_call_limit": 4})
        assert quick.status_code == 200, quick.text  # no password, no code
        tested = client.post(f"{url}/test", json={})
        assert tested.status_code == 200 and len(tests_run) == 2
        events = audit_rows(client)
        assert any(e.action == "config.ai_account_updated" and e.actor_operator_id for e in events)
        # A wrong password inside the window is still refused (no silent fallback to the window).
        wrong = client.put(url, json={"version": quick.json()["version"], "daily_call_limit": 5,
                                      "password": "wrong-password-value", "code": "000000"})  # fmt: skip
        assert wrong.status_code == 401
        # Another session of the same operator does not inherit the window.
        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.session() as db:
            rows = db.scalars(select(OperatorSession)).all()
            assert sum(r.reauth_at is not None for r in rows) == 1
            for row in rows:  # the window ends: move this session's check back 5 minutes
                if row.reauth_at is not None:
                    row.reauth_at = row.reauth_at - timedelta(minutes=5)
        expired = client.post(f"{url}/test", json={})
        assert expired.status_code == 403 and expired.json() == {"error": "reauth_required"}
        assert len(tests_run) == 2
        with context.database.session() as db:
            assert db.get(AiAccount, created["id"]).daily_call_limit == 4  # type: ignore[union-attr]

    def test_writes_need_the_csrf_token(self, client: TestClient, tests_run: Calls) -> None:
        body = {"provider": "claude", "name": "x", **reauth(client)}
        refused = client.post(ACCOUNTS, json=body, headers={"X-CSRF-Token": "forged"})
        assert refused.status_code == 403
        with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            assert db.scalars(select(AiAccount)).all() == []

    def test_anonymous_reads_are_refused(self, make_client: Any) -> None:
        anonymous = make_client(authenticated=False)
        assert anonymous.get(ACCOUNTS).status_code == 401
        assert anonymous.get(f"{API}/config/ai-providers").status_code == 401


class TestKeys:
    def test_the_key_is_write_only(self, client: TestClient, tests_run: Calls) -> None:
        created = create(client)
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["enabled"] is False and body["default_model"] == "claude-opus-5-5"
        assert body["key"]["hint"] == "…0000" and len(body["key"]["fingerprint"]) > 0
        assert body["last_test"]["state"] == "yes" and body["last_test"]["models"] == MODELS
        assert tests_run == [("claude", CLAUDE_KEY)]  # the free test got the decrypted key
        replaced = client.put(f"{ACCOUNTS}/{body['id']}/key",
                              json={"api_key": OTHER_CLAUDE_KEY, **reauth(client)})  # fmt: skip
        assert replaced.status_code == 200 and replaced.json()["key"]["hint"] == "…1111"
        tested = client.post(f"{ACCOUNTS}/{body['id']}/test", json=reauth(client))
        assert tested.status_code == 200
        texts = [created.text, replaced.text, tested.text, client.get(ACCOUNTS).text,
                 client.get(f"{ACCOUNTS}/{body['id']}").text]  # fmt: skip
        for text in texts:
            assert CLAUDE_KEY not in text and OTHER_CLAUDE_KEY not in text
            assert "test-not-a-real-key" not in text
        events = audit_rows(client)
        dumped = json.dumps([[e.action, e.summary, e.details] for e in events])
        assert "test-not-a-real-key" not in dumped
        actions = [e.action for e in events]
        for action in ("config.ai_account_created", "credential.created", "credential.replaced",
                       "credential.tested"):  # fmt: skip
            assert action in actions
        with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            creds = db.scalars(select(Credential).where(Credential.kind == "ai_api_key")).all()
            assert len(creds) == 2 and sum(c.deleted_at is None for c in creds) == 1
            for cred in creds:
                assert b"test-not-a-real-key" not in cred.ciphertext
            assert verify_chain(db).ok

    def test_a_malformed_key_is_refused_without_an_echo(self, client: TestClient,
                                                        tests_run: Calls) -> None:  # fmt: skip
        refused = create(client, key=GEMINI_KEY)
        assert refused.status_code == 422 and refused.json()["error"] == "invalid_key"
        assert GEMINI_KEY not in refused.text and tests_run == []
        too_long = create(client, key="sk-ant-" + "x" * 600)
        assert too_long.status_code == 422 and "x" * 50 not in too_long.text
        with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            assert db.scalars(select(AiAccount)).all() == []  # nothing was created

    def test_deleting_the_key_disables_the_account(self, client: TestClient,
                                                   tests_run: Calls) -> None:  # fmt: skip
        account = create(client).json()
        enabled = client.put(f"{ACCOUNTS}/{account['id']}",
                             json={"version": account["version"], "enabled": True,
                                   **reauth(client)})  # fmt: skip
        assert enabled.json()["enabled"] is True
        gone = client.post(f"{ACCOUNTS}/{account['id']}/key/delete", json=reauth(client))
        assert gone.status_code == 200 and gone.json()["enabled"] is False
        assert gone.json()["key"] is None
        again = client.post(f"{ACCOUNTS}/{account['id']}/test", json=reauth(client))
        assert again.status_code == 409 and again.json()["error"] == "key_missing"


class TestEnable:
    def test_enabling_runs_the_free_test_and_needs_it_to_pass(
        self, client: TestClient, tests_run: Calls
    ) -> None:
        account = create(client).json()
        tests_run.outcome["state"] = "no"
        refused = client.put(f"{ACCOUNTS}/{account['id']}",
                             json={"version": account["version"], "enabled": True,
                                   **reauth(client)})  # fmt: skip
        assert refused.status_code == 409 and refused.json()["error"] == "test_failed"
        assert len(tests_run) == 2  # the create test, then the enable test
        view = client.get(f"{ACCOUNTS}/{account['id']}").json()
        assert view["enabled"] is False and view["status"] == "rejected"
        tests_run.outcome["state"] = "unverified"
        ok = client.put(f"{ACCOUNTS}/{account['id']}",
                        json={"version": view["version"], "enabled": True, **reauth(client)})  # fmt: skip
        assert ok.status_code == 200 and ok.json()["enabled"] is True
        assert "credential.enabled" in [e.action for e in audit_rows(client)]

    def test_an_account_without_a_key_cannot_be_enabled(self, client: TestClient,
                                                        tests_run: Calls) -> None:  # fmt: skip
        account = create(client, key=None).json()
        assert account["key"] is None and tests_run == []
        refused = client.put(f"{ACCOUNTS}/{account['id']}",
                             json={"version": account["version"], "enabled": True,
                                   **reauth(client)})  # fmt: skip
        assert refused.status_code == 409 and refused.json()["error"] == "key_missing"

    def test_one_enabled_account_per_provider(self, client: TestClient,
                                              tests_run: Calls) -> None:  # fmt: skip
        first = create(client).json()
        second = create(client, key=OTHER_CLAUDE_KEY, name="Claude spare").json()
        for account, expected in ((first, 200), (second, 409)):
            response = client.put(f"{ACCOUNTS}/{account['id']}",
                                  json={"version": account["version"], "enabled": True,
                                        **reauth(client)})  # fmt: skip
            assert response.status_code == expected, response.text
        assert response.json()["error"] == "provider_already_enabled"

    def test_a_stale_version_is_a_conflict(self, client: TestClient, tests_run: Calls) -> None:
        account = create(client).json()
        url = f"{ACCOUNTS}/{account['id']}"
        first = client.put(url, json={"version": account["version"], "daily_call_limit": 3,
                                      **reauth(client)})  # fmt: skip
        assert first.status_code == 200 and first.json()["daily_call_limit"] == 3
        stale = client.put(url, json={"version": account["version"], "daily_call_limit": 7,
                                      **reauth(client)})  # fmt: skip
        assert stale.status_code == 409 and stale.json()["error"] == "version_conflict"
        assert client.get(url).json()["daily_call_limit"] == 3

    def test_settings_are_validated(self, client: TestClient, tests_run: Calls) -> None:
        account = create(client).json()
        url = f"{ACCOUNTS}/{account['id']}"
        for field, value, code in [("daily_call_limit", -1, "invalid_limit"),
                                   ("daily_call_limit", 5000, "invalid_limit"),
                                   ("timeout_seconds", 1, "invalid_timeout"),
                                   ("default_model", "bad model!", "invalid_model"),
                                   ("name", "", "invalid_name")]:  # fmt: skip
            response = client.put(url, json={"version": account["version"], field: value,
                                             **reauth(client)})  # fmt: skip
            assert response.status_code == 422 and response.json()["error"] == code, field
        assert create(client, name="Claude main").json()["error"] == "name_taken"
        bad = create(client, provider="mistral", name="other")
        assert bad.status_code == 422


class TestDelete:
    def test_delete_soft_deletes_the_account_and_its_key(self, client: TestClient,
                                                         tests_run: Calls) -> None:  # fmt: skip
        account = create(client).json()
        deleted = client.post(f"{ACCOUNTS}/{account['id']}/delete", json=reauth(client))
        assert deleted.status_code == 200
        assert client.get(ACCOUNTS).json()["accounts"] == []
        assert client.get(f"{ACCOUNTS}/{account['id']}").status_code == 404
        with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            assert db.scalars(select(Credential).where(
                Credential.deleted_at.is_(None), Credential.kind == "ai_api_key")).all() == []  # fmt: skip
            assert len(db.scalars(select(AiAccountTest)).all()) == 1  # history kept
        assert create(client).status_code == 201  # the name is free again


def test_providers_view(client: TestClient) -> None:
    body = client.get(f"{API}/config/ai-providers").json()
    ids = [p["id"] for p in body["providers"]]
    assert ids == ["claude", "gpt", "gemini", "deepseek", "nvidia"]
    claude = body["providers"][0]
    assert claude["default_model"] == "claude-opus-5-5"
    assert body["paid_analysis_enabled"] is False and body["paid_analysis_allowed"] is False


def test_a_deepseek_api_account_starts_without_the_nvidia_model(client: TestClient,
                                                               tests_run: Calls) -> None:  # fmt: skip
    direct = "sk-" + "test-not-a-real-key-" + "0" * 8
    body = create(client, key=direct, provider="deepseek", name="DeepSeek main").json()
    assert body["default_model"] is None and tests_run[-1] == ("deepseek", direct)
    nvidia = create(client, key=NVIDIA_KEY, provider="deepseek", name="NVIDIA main").json()
    assert nvidia["default_model"] == "deepseek-ai/deepseek-v3.2"


class TestPaidSwitch:
    """ADR-0018 Amendment 2: the panel turns real analysis on/off, within the server switch."""

    URL = f"{API}/config/paid-analysis"

    def research(self, client: TestClient) -> httpx.Response:
        return client.post(f"{API}/analysis/requests", json={
            "instrument": "EURUSD", "timeframe": "M15", "mode": "research", "agents": ["claude"]})  # fmt: skip

    def test_off_by_default_and_toggled_with_reauth(self, make_client: Any) -> None:
        client = make_client(paid_analysis_enabled=True, paid_switch=False)
        view = client.get(f"{API}/config/ai-providers").json()
        assert view["paid_analysis_allowed"] is True and view["paid_analysis_enabled"] is False
        refused = self.research(client)
        assert refused.status_code == 403 and "Settings → AI Providers" in refused.text
        assert client.put(self.URL, json={"enabled": True}).status_code == 403  # reauth_required
        wrong = client.put(self.URL, json={"enabled": True, "password": "wrong-password-value",
                                           "code": "000000"})  # fmt: skip
        assert wrong.status_code == 401
        on = client.put(self.URL, json={"enabled": True, **reauth(client)})
        assert on.status_code == 200 and on.json()["paid_analysis_enabled"] is True
        assert client.get(f"{API}/analysis/config").json()["paid_enabled"] is True
        off = client.put(self.URL, json={"enabled": False})  # inside the 5-minute window
        assert off.status_code == 200 and off.json()["paid_analysis_enabled"] is False
        actions = [e.action for e in audit_rows(client)]
        assert (
            "config.paid_analysis_enabled" in actions and "config.paid_analysis_disabled" in actions
        )

    def test_the_server_switch_is_the_ceiling(self, client: TestClient) -> None:
        refused = client.put(self.URL, json={"enabled": True, **reauth(client)})
        assert refused.status_code == 409 and refused.json()["error"] == "server_disabled"
        assert client.get(f"{API}/config/ai-providers").json()["paid_analysis_enabled"] is False
        context = client.app.state.context  # type: ignore[attr-defined]
        assert context.analysis.paid_switch()["enabled"] is False


# --------------------------------------------------------------------------- analysis integration
class TestAnalysisUsesTheAccount:
    """A paid run calls the enabled account's API with its key, once, and counts the limit."""

    @pytest.fixture
    def paid(self, make_client: Any, tests_run: Calls,
             monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, list[Any]]:  # fmt: skip
        from datetime import UTC, datetime

        from maq_api.services import api_agents
        from maq_api.services.analysis import SimulatedAgent
        from maq_brokers.mt5 import Mt5Broker
        from maq_core.clock import ManualClock
        from tests.fakes.mt5_server import SimulatedTerminal

        now = datetime.now(UTC).replace(microsecond=0)
        sim = SimulatedTerminal(now=now)
        sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
        sim.set_rates("EURUSD", [1.08 + i * 0.0001 for i in range(120)],
                      start=int(now.timestamp()) - 60 * 120)  # fmt: skip
        client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)),
                             paid_analysis_enabled=True, instruments=("EURUSD",))  # fmt: skip
        client.post(f"{API}/gateway/diagnostics")
        calls: list[Any] = []

        def fake_claude(key: str, model: str, timeout: float) -> Any:
            def complete(system: str, prompt: str) -> api_agents.ApiCall:
                calls.append((key, model, timeout, "Market snapshot" in prompt, bool(system)))
                signal = SimulatedAgent("claude").generate_signal(
                    {"symbol": "EURUSD", "timeframe": "M15"}
                )
                for name in ("simulated", "confidence_basis", "model_name"):
                    signal.pop(name)
                text = "Here you go:\n" + json.dumps(signal)
                return api_agents.ApiCall(text, "claude-opus-5-5", {"prompt_tokens": 900,
                                                                    "completion_tokens": 120})  # fmt: skip

            return complete

        monkeypatch.setattr(api_agents, "claude_completion", fake_claude)
        monkeypatch.setenv("PATH", "")  # no CLI agent, whatever is installed on this computer: only the account can answer
        return client, calls

    def run(self, client: TestClient) -> httpx.Response:
        return client.post(f"{API}/analysis/requests", json={
            "instrument": "EURUSD", "timeframe": "M15", "mode": "research", "agents": ["claude"]})  # fmt: skip

    def test_a_run_uses_the_key_once_and_counts_the_daily_limit(
        self, paid: tuple[TestClient, list[Any]]
    ) -> None:
        import time

        from maq_api.db.models import AgentOutput

        client, calls = paid
        service = client.app.state.context.analysis  # type: ignore[attr-defined]
        assert service.selectable_agents()["claude"] is not None  # no account yet: CLI rules
        account = create(client, daily_call_limit=1, timeout_seconds=60).json()
        enabled = client.put(f"{ACCOUNTS}/{account['id']}",
                             json={"version": account["version"], "enabled": True,
                                   **reauth(client)}).json()  # fmt: skip
        assert enabled["enabled"] is True
        assert service.selectable_agents()["claude"] is None
        assert service.provider_timeouts()["claude"] == 60
        created = self.run(client)
        assert created.status_code == 201, created.text
        body = created.json()
        confirmed = client.post(f"{API}/analysis/requests/{body['id']}/confirm",
                                json={"confirmation_code": body["confirmation_code"],
                                      "acknowledge_costs": True})  # fmt: skip
        assert confirmed.status_code == 200, confirmed.text
        deadline, state = time.monotonic() + 10, {}
        while time.monotonic() < deadline:
            state = client.get(f"{API}/analysis/requests/{body['id']}").json()
            if state["state"] not in ("queued", "running"):
                break
            time.sleep(0.02)
        assert state["state"] == "completed", json.dumps(state)[:3000]
        assert calls == [(CLAUDE_KEY, "claude-opus-5-5", 60.0, True, True)]  # exactly one call
        with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            output = db.scalars(select(AgentOutput).where(AgentOutput.agent_id == "claude")).one()
            assert output.ai_account_id == account["id"] and output.tokens_in == 900
        assert "test-not-a-real-key" not in json.dumps(state)
        view = client.get(f"{ACCOUNTS}/{account['id']}").json()
        assert view["calls_today"] == 1
        assert "daily limit reached (1/1" in str(service.selectable_agents()["claude"])
        refused = self.run(client)
        assert refused.status_code == 409 and "daily limit" in refused.text
        assert len(calls) == 1


class TestAdapters:
    def claude(self, monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]) -> list[Any]:
        import anthropic
        import httpx2

        seen: list[Any] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(json.loads(request.content))
            return httpx2.Response(200, json={
                "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": answer.get("text", "")}],
                "stop_reason": answer["stop"], "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 5}})  # fmt: skip

        real = anthropic.Anthropic

        def client(**kwargs: Any) -> Any:
            assert kwargs["max_retries"] == 0
            return real(
                **kwargs, http_client=httpx2.Client(transport=httpx2.MockTransport(handler))
            )

        monkeypatch.setattr(anthropic, "Anthropic", client)
        return seen

    def test_claude_messages_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from maq_api.services import api_agents

        seen = self.claude(monkeypatch, {"stop": "end_turn", "text": '{"action": "HOLD"}'})
        call = api_agents.claude_completion(CLAUDE_KEY, "claude-opus-5-5", 30)("sys", "user")
        assert call.text == '{"action": "HOLD"}' and call.model == "claude-opus-5-5"
        assert call.usage == {"prompt_tokens": 10, "completion_tokens": 5}
        assert call.meta == {"finish_reason": "end_turn"}
        body = seen[0]
        assert body["model"] == "claude-opus-5-5" and body["system"] == "sys"
        assert body["messages"] == [{"role": "user", "content": "user"}]
        assert "thinking" not in body and "budget_tokens" not in json.dumps(body)

    @pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
    def test_claude_refusal_or_cut_off_is_an_error(self, monkeypatch: pytest.MonkeyPatch,
                                                   stop: str) -> None:  # fmt: skip
        from maq_api.services import api_agents

        seen = self.claude(monkeypatch, {"stop": stop, "text": '{"action": "BUY"}'})
        with pytest.raises(api_agents.ProviderOutputError):
            api_agents.claude_completion(CLAUDE_KEY, "claude-opus-5-5", 30)("sys", "user")
        assert len(seen) == 1  # never retried

    def openai(self, monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]) -> list[Any]:
        import httpx2
        import openai

        seen: list[Any] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(json.loads(request.content))
            usage: dict[str, Any] = {"prompt_tokens": 11, "completion_tokens": answer["completion"],
                                     "total_tokens": 11 + answer["completion"]}  # fmt: skip
            if answer.get("reasoning") is not None:
                usage["completion_tokens_details"] = {"reasoning_tokens": answer["reasoning"]}
            return httpx2.Response(200, json={
                "id": "c1", "object": "chat.completion", "created": 0, "model": "deepseek-v3.2",
                "choices": [{"index": 0, "finish_reason": answer["finish"],
                             "message": {"role": "assistant", "content": answer["content"]}}],
                "usage": usage})  # fmt: skip

        real = openai.OpenAI

        def client(**kwargs: Any) -> Any:
            assert kwargs["max_retries"] == 0
            return real(
                **kwargs, http_client=httpx2.Client(transport=httpx2.MockTransport(handler))
            )

        monkeypatch.setattr(openai, "OpenAI", client)
        return seen

    def test_openai_call_reports_finish_reason_and_reasoning_tokens(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from maq_api.services import api_agents

        self.openai(monkeypatch, {"finish": "stop", "content": '{"action": "SELL"}',
                                  "completion": 900, "reasoning": 700})  # fmt: skip
        call = api_agents.openai_completion("sk-test", "deepseek-v3.2", 30)("sys", "user")
        assert call.text == '{"action": "SELL"}'
        assert call.usage == {"prompt_tokens": 11, "completion_tokens": 900}
        assert call.meta == {"finish_reason": "stop", "completion_tokens": 900,
                             "reasoning_tokens": 700}  # fmt: skip

    def test_an_exhausted_token_budget_is_a_cut_off_not_no_content(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """F17 audit: DeepSeek spent the budget on reasoning; the empty answer read "no content"."""
        from maq_api.services import api_agents

        seen = self.openai(monkeypatch, {"finish": "length", "content": "",
                                         "completion": 8192, "reasoning": 8192})  # fmt: skip
        with pytest.raises(api_agents.ProviderOutputError) as raised:
            api_agents.openai_completion("sk-test", "deepseek-v3.2", 30)("sys", "user")
        text = str(raised.value)
        assert "cut off" in text and "finish_reason: length" in text and "no content" not in text
        assert "completion_tokens: 8192" in text and "reasoning_tokens: 8192" in text
        assert len(seen) == 1  # never retried

    def test_empty_content_names_its_finish_reason(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from maq_api.services import api_agents

        seen = self.openai(monkeypatch, {"finish": "content_filter", "content": "",
                                         "completion": 0, "reasoning": None})  # fmt: skip
        with pytest.raises(api_agents.ProviderOutputError) as raised:
            api_agents.openai_completion("sk-test", "deepseek-v3.2", 30)("sys", "user")
        assert "no content (finish_reason: content_filter" in str(raised.value)
        assert len(seen) == 1

    def test_the_signal_keeps_the_provider_meta(self) -> None:
        from maq_api.services import api_agents

        account = api_agents.ResolvedAccount("a1", "deepseek", "deepseek-v3.2", 30, "sk-test")
        call = api_agents.ApiCall('{"action": "HOLD"}', "deepseek-v3.2", None,
                                  {"finish_reason": "stop", "reasoning_tokens": 12})  # fmt: skip
        agent = api_agents.ApiSignalAgent(
            name="deepseek",
            account=account,
            provider_label="DeepSeek API",
            complete=lambda system, prompt: call,
            system_prompt="sys",
            prompt_for=lambda snapshot: "user",
            parse=lambda text: {"action": "HOLD"},
        )
        signal = agent.generate_signal({})
        assert signal["provider_meta"] == {"finish_reason": "stop", "reasoning_tokens": 12}
        assert signal["model"] == "deepseek"

    def test_gemini_generate_content(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from maq_api.services import api_agents

        seen: list[Any] = []

        def fake_post(url: str, **kwargs: Any) -> httpx.Response:
            seen.append((url, kwargs))
            return httpx.Response(200, json={
                "candidates": [{"finishReason": "STOP", "content": {"parts": [
                    {"text": "thinking...", "thought": True}, {"text": '{"action": "SELL"}'}]}}],
                "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3},
                "modelVersion": "gemini-3-pro"})  # fmt: skip

        monkeypatch.setattr(httpx, "post", fake_post)
        call = api_agents.gemini_completion(GEMINI_KEY, "gemini-3-pro", 30)("sys", "user")
        assert call.text == '{"action": "SELL"}' and call.usage == {"prompt_tokens": 7,
                                                                    "completion_tokens": 3}  # fmt: skip
        assert call.meta == {
            "finish_reason": "STOP",
            "reasoning_tokens": None,
            "requested_model": "gemini-3-pro",
            "response_model_version": "gemini-3-pro",
        }
        url, kwargs = seen[0]
        assert url.endswith("/models/gemini-3-pro:generateContent") and GEMINI_KEY not in url
        assert kwargs["headers"] == {"x-goog-api-key": GEMINI_KEY}

    def test_gemini_thinking_tokens_count_as_billed_output(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Gemini bills thoughtsTokenCount as output; candidatesTokenCount alone under-counted."""
        from maq_api.services import api_agents

        monkeypatch.setattr(httpx, "post", lambda url, **_: httpx.Response(200, json={
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{}"}]}}],
            "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3,
                              "thoughtsTokenCount": 40},
            "modelVersion": "gemini-3.8-flash"}))  # fmt: skip
        call = api_agents.gemini_completion(GEMINI_KEY, "gemini-3.8-flash", 30)("sys", "user")
        assert call.usage == {"prompt_tokens": 7, "completion_tokens": 43}
        assert call.meta["reasoning_tokens"] == 40

    def test_gemini_alias_resolution_is_recorded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """P-03 follow-up: the configured name and the model Google answered with are both kept;
        the priced model is the answered one, and a missing modelVersion is recorded as None."""
        from maq_api.services import api_agents

        body = {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{}"}]}}],
            "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3},
        }
        monkeypatch.setattr(
            httpx,
            "post",
            lambda url, **_: httpx.Response(
                200, json={**body, "modelVersion": "gemini-4-hydrogen-001"}
            ),
        )
        call = api_agents.gemini_completion(GEMINI_KEY, "gemini-4-hydrogen", 30)("sys", "user")
        assert call.model == "gemini-4-hydrogen-001"
        assert call.meta["requested_model"] == "gemini-4-hydrogen"
        assert call.meta["response_model_version"] == "gemini-4-hydrogen-001"
        monkeypatch.setattr(httpx, "post", lambda url, **_: httpx.Response(200, json=body))
        call = api_agents.gemini_completion(GEMINI_KEY, "gemini-4-hydrogen", 30)("sys", "user")
        assert call.model == "gemini-4-hydrogen" and call.meta["response_model_version"] is None

    def test_a_gemini_error_carries_the_providers_reason(self,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        """Found live 2026-11-19: a bare "HTTP 404" hid "no longer available to new users"."""
        from maq_api.services import api_agents

        monkeypatch.setattr(httpx, "post", lambda url, **_: httpx.Response(404, json={"error": {
            "code": 404, "status": "NOT_FOUND", "message": "This model models/gemini-2.5-flash "
            "is no longer available to new users."}}))  # fmt: skip
        with pytest.raises(api_agents.ProviderOutputError) as raised:
            api_agents.gemini_completion(GEMINI_KEY, "gemini-2.5-flash", 30)("sys", "user")
        assert "HTTP 404" in str(raised.value) and "no longer available" in str(raised.value)
        assert GEMINI_KEY not in str(raised.value)

    def test_deepseek_uses_the_nvidia_endpoint_and_config(self,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        from maq_api.services import api_agents

        seen: dict[str, Any] = {}

        def fake(key: str, model: str, timeout: float, **kwargs: Any) -> Any:
            seen.update(key=key, model=model, timeout=timeout, **kwargs)
            return lambda system, prompt: None

        monkeypatch.setattr(api_agents, "openai_completion", fake)
        account = api_agents.ResolvedAccount("a1", "deepseek", "deepseek-ai/deepseek-v3.2", 90,
                                             NVIDIA_KEY)  # fmt: skip
        params = api_agents.DeepSeekParams("https://nvidia.invalid/v1", 1.0, 0.95, 8192, True)
        api_agents.completion_for(account, params)
        assert seen["base_url"] == "https://nvidia.invalid/v1" and seen["timeout"] == 90.0
        assert seen["extra"]["extra_body"] == {"chat_template_kwargs": {"thinking": True}}
        assert NVIDIA_KEY not in repr(account)
        direct = api_agents.ResolvedAccount("a2", "deepseek", "deepseek-chat", 90,
                                            "sk-" + "test-not-a-real-key-" + "0" * 8)  # fmt: skip
        api_agents.completion_for(direct, params)
        assert seen["base_url"] == "https://api.deepseek.com"
        assert seen["extra"]["extra_body"] == {"thinking": {"type": "enabled"}}

    @pytest.mark.parametrize("thinking, sent", [(False, "disabled"), (True, "enabled")])
    def test_the_direct_deepseek_api_gets_the_configured_thinking_switch(
        self, monkeypatch: pytest.MonkeyPatch, thinking: bool, sent: str
    ) -> None:
        """v03.4.8 (S-01): deepseek-flash on api.deepseek.com thinks by default; the configured
        ``thinking: false`` was only sent to NVIDIA, so 8192-token reasoning cut-offs followed.
        Checked on the wire (recorded request body), no provider is contacted."""
        from maq_api.services import api_agents

        seen = self.openai(monkeypatch, {"finish": "stop", "content": '{"action": "HOLD"}',
                                         "completion": 300, "reasoning": None})  # fmt: skip
        account = api_agents.ResolvedAccount("a2", "deepseek", "deepseek-flash", 90,
                                             "sk-" + "test-not-a-real-key-" + "0" * 8)  # fmt: skip
        params = api_agents.DeepSeekParams("https://nvidia.invalid/v1", 1.0, 0.95, 8192, thinking)
        call = api_agents.completion_for(account, params)("sys", "user")
        assert call.text == '{"action": "HOLD"}' and len(seen) == 1
        body = seen[0]
        assert body["thinking"] == {"type": sent} and "chat_template_kwargs" not in body
        assert body["model"] == "deepseek-flash" and body["max_tokens"] == 8192
        assert body["temperature"] == 1.0 and body["top_p"] == 0.95

    def test_the_shipped_config_turns_deepseek_thinking_off(self) -> None:
        from maq_core.config import load_config

        defaults = load_config(Path(__file__).resolve().parents[3] / "config", environ={}).deepseek
        assert defaults.request_defaults.thinking is False  # what the direct API now receives

    def test_a_cut_off_answer_keeps_its_billed_tokens(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """v03.4.8: a reasoning cut-off is billed (8192 output tokens) but recorded no tokens, so the
        cost estimate missed every failed DeepSeek call. The usage now travels with the error."""
        from maq_api.services import api_agents

        self.openai(monkeypatch, {"finish": "length", "content": "",
                                  "completion": 8192, "reasoning": 8192})  # fmt: skip
        account = api_agents.ResolvedAccount("a2", "deepseek", "deepseek-flash", 90, "sk-test")
        agent = api_agents.ApiSignalAgent(
            name="deepseek", account=account, provider_label="DeepSeek API",
            complete=api_agents.openai_completion("sk-test", "deepseek-flash", 30),
            system_prompt="sys", prompt_for=lambda snapshot: "user",
            parse=lambda text: {"action": "HOLD"},
        )  # fmt: skip
        with pytest.raises(api_agents.ProviderOutputError):
            agent.generate_signal({})
        assert agent.last_usage == {"prompt_tokens": 11, "completion_tokens": 8192}

    @pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
    def test_a_claude_refusal_or_cut_off_keeps_its_tokens(self, monkeypatch: pytest.MonkeyPatch,
                                                         stop: str) -> None:  # fmt: skip
        from maq_api.services import api_agents

        self.claude(monkeypatch, {"stop": stop, "text": ""})
        with pytest.raises(api_agents.ProviderOutputError) as raised:
            api_agents.claude_completion(CLAUDE_KEY, "claude-sonnet-5-5", 30)("sys", "user")
        assert raised.value.usage == {"prompt_tokens": 10, "completion_tokens": 5}

    def test_a_gemini_early_stop_keeps_its_tokens(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from maq_api.services import api_agents

        monkeypatch.setattr(httpx, "post", lambda url, **_: httpx.Response(200, json={
            "candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "{"}]}}],
            "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3,
                              "thoughtsTokenCount": 40}}))  # fmt: skip
        with pytest.raises(api_agents.ProviderOutputError) as raised:
            api_agents.gemini_completion(GEMINI_KEY, "gemini-4-hydrogen", 30)("sys", "user")
        assert raised.value.usage == {"prompt_tokens": 7, "completion_tokens": 43}


class TestAgentsPage:
    def test_an_account_turns_the_cli_agent_into_an_api_agent(self, client: TestClient,
                                                              tests_run: Calls) -> None:  # fmt: skip
        account = create(client).json()
        client.put(f"{ACCOUNTS}/{account['id']}",
                   json={"version": account["version"], "enabled": True, **reauth(client)})  # fmt: skip
        agents = {a["id"]: a for a in client.get(f"{API}/agents").json()}
        claude = agents["claude"]
        assert claude["transport"] == "api" and claude["configured"] is True
        assert (
            claude["provider"] == "Anthropic (Claude) API" and claude["model"] == "claude-opus-5-5"
        )
        assert claude["readiness"]["installed"]["state"] == "not_applicable"
        assert claude["readiness"]["authenticated"]["state"] == "yes"
        assert claude["readiness"]["reachable"]["state"] == "yes"
        assert agents["gpt"]["transport"] == "cli"  # no account: unchanged
        probed = {r["agent_id"]: r for r in client.post(f"{API}/agents/probe").json()}
        assert (
            probed["claude"]["available"] is True and probed["claude"]["detail"] == "key accepted"
        )
        assert tests_run == [("claude", CLAUDE_KEY), ("claude", CLAUDE_KEY)]  # probe sent nothing
        again = {a["id"]: a for a in client.get(f"{API}/agents").json()}
        assert again["claude"]["readiness"]["authenticated"]["state"] == "yes"

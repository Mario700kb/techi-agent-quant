"""Security boundaries of the dashboard API.

* no route can place, close, modify or cancel an order (route inventory);
* the only writes are UI preferences and a local-file ingest;
* secrets, prompts and full account numbers never appear in a response;
* error responses do not leak internals; security headers are set.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from maq_api.app import ALLOWED_WRITE_ROUTES, API_PREFIX
from maq_api.redaction import REDACTED, mask_login, redact

ORDERISH = re.compile(
    r"order|execut|trade(?!s/closed)|position.*(close|modify)|flatten|kill|submit|cancel|live", re.I
)


class RouteInfo:
    def __init__(self, path: str, methods: set[str]) -> None:
        self.path, self.methods = path, methods


def api_routes(client: TestClient) -> list[RouteInfo]:
    """Every (path, methods) the app serves, including routes inside included routers."""
    found: list[RouteInfo] = []

    def walk(routes: Any) -> None:
        for route in routes:
            nested = getattr(route, "effective_candidates", None)
            if callable(nested):  # FastAPI >= 0.16x keeps included routers nested
                walk(nested())
            elif isinstance(route, APIRoute) or getattr(route, "methods", None):
                found.append(RouteInfo(route.path, set(route.methods or ())))

    walk(client.app.routes)  # type: ignore[attr-defined]
    assert len(found) > 20, "route discovery found too few routes"
    return found


class TestRouteInventory:
    def test_only_allowlisted_routes_write(self, client: TestClient) -> None:
        writes = {
            (method, route.path)
            for route in api_routes(client)
            for method in route.methods
            if method not in ("GET", "HEAD")
        }
        assert writes == ALLOWED_WRITE_ROUTES

    def test_no_route_looks_like_an_order_endpoint(self, client: TestClient) -> None:
        suspicious = [
            route.path for route in api_routes(client)
            if ORDERISH.search(route.path.removeprefix(API_PREFIX))
            and route.path not in (f"{API_PREFIX}/trading/positions", f"{API_PREFIX}/trading/deals",
                                   f"{API_PREFIX}/livez",
                                   # A4: the read-only trades of a research evidence record (GET only)
                                   f"{API_PREFIX}/research/evidence/{{evidence_id}}/trades")
        ]  # fmt: skip
        assert suspicious == []

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("POST", "/api/v1/orders"),
            ("POST", "/api/v1/trading/orders"),
            ("POST", "/api/v1/trading/positions"),
            ("DELETE", "/api/v1/trading/positions/1"),
            ("POST", "/api/v1/positions/1/close"),
            ("POST", "/api/v1/execution/enable"),
            ("POST", "/api/v1/kill-switch/release"),
            ("POST", "/api/v1/analysis-runs"),
            ("PUT", "/api/v1/settings/risk"),
            ("PUT", "/api/v1/settings/execution"),
        ],
    )
    def test_order_like_requests_are_not_routable(
        self, client: TestClient, method: str, path: str
    ) -> None:
        assert client.request(method, path, json={}).status_code in (404, 405)

    def test_openapi_lists_no_order_operations(self, make_client: Any) -> None:
        spec = make_client(enable_docs=True).get("/api/v1/openapi.json").json()
        for path, operations in spec["paths"].items():
            for method in operations:
                if method in ("post", "put", "patch", "delete"):
                    assert (method.upper(), path) in ALLOWED_WRITE_ROUTES


SECRET_KEY = "nvapi-SUPERSECRETVALUE1234567890"
GATEWAY_TOKEN = "gw-token-SECRET-abcdefghijklmnop"
SYSTEM_PROMPT_MARKER = "You are a quantitative trading analyst"


def test_secrets_and_prompts_never_reach_a_response(
    make_client: Any, samples: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NVIDIA_API_KEY", SECRET_KEY)
    cycle = samples.run_loop_cycle()
    cycle["signals"][0].update(
        api_key="sk-live-ABCDEFGHIJKLMNOPQRSTUV",
        prompt=f"{SYSTEM_PROMPT_MARKER} ... full prompt",
        analysis={"setup": f"note with a key {SECRET_KEY} inside"},
    )
    cycle["account"] = {"login": 87654321, "password": "hunter2-password", "trade_mode": 0}
    samples.write_cycle("20261114T090000Z_EURUSD.json", cycle)
    client = make_client(gateway_url="http://127.0.0.1:9", gateway_token=GATEWAY_TOKEN)
    client.post("/api/v1/ingest")
    run_id = client.get("/api/v1/analysis-runs").json()["items"][0]["id"]
    signal_id = client.get("/api/v1/signals").json()["items"][0]["id"]
    paths = [
        "/api/v1/overview", "/api/v1/health", "/api/v1/agents", "/api/v1/agents/gpt",
        f"/api/v1/analysis-runs/{run_id}", "/api/v1/signals", f"/api/v1/signals/{signal_id}",
        "/api/v1/risk", "/api/v1/broker", "/api/v1/settings", "/api/v1/events",
        "/api/v1/openapi.json",
    ]  # fmt: skip
    for path in paths:
        body = client.get(path).text
        for secret in (SECRET_KEY, GATEWAY_TOKEN, "sk-live-ABCDEF", "hunter2", "87654321",
                       SYSTEM_PROMPT_MARKER):  # fmt: skip
            assert secret not in body, f"{secret!r} leaked from {path}"
    providers = {p["agent_id"]: p for p in client.get("/api/v1/health").json()["providers"]}
    assert providers["deepseek"]["configured"] is True  # set, but the value is not shown
    detail = client.get(f"/api/v1/analysis-runs/{run_id}").json()
    assert detail["run"]["data_origin"] == "demo"  # trade_mode 0 was recorded


def test_the_stored_payloads_are_redacted(make_client: Any, samples: Any) -> None:
    from sqlalchemy import select

    from maq_api.db.models import AgentOutput

    cycle = samples.run_loop_cycle()
    cycle["signals"][0]["token"] = "abcdefghijklmnopqrstuvwxyz"
    samples.write_cycle("20261114T090000Z_EURUSD.json", cycle)
    client = make_client()
    client.post("/api/v1/ingest")
    context = client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as session:
        payloads = [o.payload for o in session.scalars(select(AgentOutput)) if o.payload]
    assert any(p.get("token") == REDACTED for p in payloads)


def no_raise(client: TestClient) -> TestClient:
    """The same signed-in browser, but 500s are returned instead of raised."""
    return TestClient(client.app, base_url=str(client.base_url), client=("127.0.0.1", 50000),
                      headers=dict(client.headers), cookies=client.cookies,
                      raise_server_exceptions=False)  # fmt: skip


def test_errors_do_not_leak_internals(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from maq_api.routes import system

    def boom(*_: Any, **__: Any) -> Any:
        raise RuntimeError("postgresql://user:secret@db/prod failed at /srv/app/x.py")

    monkeypatch.setattr(system, "components", boom)
    response = no_raise(client).get("/api/v1/health")
    assert response.status_code == 500
    # T-WEB-06: no exception class name outside development (CLOUD_SECURITY §2.7).
    assert response.json() == {"error": "internal_error"}
    assert "secret" not in response.text


def test_development_mode_names_the_exception_class(
    make_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maq_api.routes import system

    def boom(*_: Any, **__: Any) -> Any:
        raise RuntimeError("postgresql://user:secret@db/prod")

    monkeypatch.setattr(system, "components", boom)
    response = no_raise(make_client(development=True)).get("/api/v1/health")
    assert response.json() == {"error": "internal_error", "detail": "RuntimeError"}
    assert "secret" not in response.text


def test_security_headers_and_cors(client: TestClient, make_client: Any) -> None:
    response = client.get("/api/v1/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert "camera=()" in response.headers["permissions-policy"]
    assert response.headers["cache-control"] == "no-store"  # T-WEB-03
    csp = response.headers["content-security-policy"]
    for directive in ("frame-ancestors 'none'", "base-uri 'none'", "object-src 'none'",
                      "form-action 'self'"):  # fmt: skip
        assert directive in csp
    # CORS is off by default (the SPA is same-origin, ADR-0015 §4) ...
    default = client.options(
        "/api/v1/health",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in default.headers
    # ... and only an explicitly configured origin is granted.
    configured = make_client(cors_origins=("http://localhost:5173",))
    allowed = configured.options(
        "/api/v1/health",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"
    denied = configured.options(
        "/api/v1/health",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in denied.headers


def test_default_bind_is_local(settings: Any) -> None:
    assert settings.host == "127.0.0.1"
    assert "gateway_token" not in repr(settings)


class TestRedaction:
    def test_nested_secrets_prompts_and_logins(self) -> None:
        value = {
            "api_key_env": "NVIDIA_API_KEY",  # the variable's *name* is fine
            "API_KEY": "x", "Authorization": "Bearer abc", "nested": [{"password": "p"}],
            "prompt": "long system prompt", "login": 12345678,
            "text": "header Bearer abcdefghijklmnop and nvapi-abcdefghijklmnopqrstu",
        }  # fmt: skip
        out = redact(value)
        assert out["api_key_env"] == "NVIDIA_API_KEY"
        assert out["API_KEY"] == out["Authorization"] == REDACTED
        assert out["nested"][0]["password"] == REDACTED
        assert out["prompt"] == "[omitted: prompt]"
        assert out["login"] == "*****678"
        assert "abcdefghijklmnop" not in out["text"]

    def test_size_and_depth_are_bounded(self) -> None:
        deep: dict[str, Any] = {}
        node = deep
        for _ in range(30):
            node["x"] = {}
            node = node["x"]
        assert "too deep" in str(redact(deep))
        assert len(redact("y" * 10_000)) < 4_100
        assert len(redact(list(range(2_000)))) == 501
        assert redact(float("nan")) is None

    def test_mask_login(self) -> None:
        assert mask_login(None) is None
        assert mask_login(42) == "*42"
        assert mask_login("12345678") == "*****678"


def test_token_counts_are_kept_but_token_secrets_are_not() -> None:
    """P-03 follow-up: usage counts survive redaction; anything that could be a credential does not."""
    from maq_api.redaction import REDACTED, redact

    out = redact(
        {
            "provider_meta": {
                "finish_reason": "STOP",
                "reasoning_tokens": 812,
                "prompt_tokens": 9000,
                "tokens_in": 1,
                "total_tokens": 2.0,
                "token_count": 3,
            }
        }
    )
    assert out["provider_meta"] == {
        "finish_reason": "STOP",
        "reasoning_tokens": 812,
        "prompt_tokens": 9000,
        "tokens_in": 1,
        "total_tokens": 2.0,
        "token_count": 3,
    }
    secrets = redact(
        {
            "token": 123456,
            "access_token": 987654321,
            "gateway_token": "abc",
            "reasoning_tokens": "sk-live-abcdefghijklmnopqrstu",
            "refresh_token": 5,
            "tokens": True,
        }
    )
    assert all(v == REDACTED for v in secrets.values()), secrets

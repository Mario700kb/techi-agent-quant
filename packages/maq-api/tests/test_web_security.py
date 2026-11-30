"""Phase 3.2a / M3 exposure hardening: Host, Origin, proxy trust, bind policy, docs, *_FILE.

T-WEB-01/02/03/04, T-LIVE-01 (the 401 half lands with M5), T-PROXY-01, T-SEC-C03,
T-AUTH-15/16 (ADR-0015 §4-8).
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from maq_api import cli
from maq_api.app import create_app
from maq_api.permissions import ENROLMENT_ROUTES, PUBLIC_ROUTES, ROUTE_PERMISSIONS
from maq_api.secret_files import SettingsError, secret_setting
from maq_api.settings import ApiSettings, is_loopback_host, normalize_origin
from maq_api.web_security import HostOriginGuard, host_of, origin_of


def raw_client(settings: ApiSettings, *, base_url: str = "http://127.0.0.1:8000",
               client: tuple[str, int] = ("127.0.0.1", 50000), **app_kwargs: Any) -> TestClient:  # fmt: skip
    return TestClient(create_app(settings, **app_kwargs), base_url=base_url, client=client)


class TestHost:
    @pytest.mark.parametrize("base", ["http://evil.example", "http://127.0.0.2:8000",
                                      "http://localhost.evil.example"])  # fmt: skip
    def test_unknown_host_is_400(self, settings: ApiSettings, base: str) -> None:
        with raw_client(settings, base_url=base) as client:
            response = client.get("/api/v1/livez")
        assert response.status_code == 400 and response.json() == {"error": "invalid_host"}
        assert response.headers["x-frame-options"] == "DENY"  # headers even on refusals

    @pytest.mark.parametrize("base", ["http://127.0.0.1:8000", "http://localhost:8000",
                                      "http://[::1]:8000"])  # fmt: skip
    def test_loopback_hosts_are_allowed_by_default(self, settings: ApiSettings, base: str) -> None:
        with raw_client(settings, base_url=base) as client:
            assert client.get("/api/v1/livez").json() == {"status": "ok"}

    @pytest.mark.parametrize(
        ("header", "host"),
        [("example.org", "example.org"), ("Example.ORG:443", "example.org"), ("[::1]:8000", "::1"),
         ("[::1]", "::1"), ("", None), ("a b", None), ("x@y", None), ("[::1]x", None),
         ("host:port", None)],
    )  # fmt: skip
    def test_host_parsing(self, header: str, host: str | None) -> None:
        assert host_of(header) == host

    def test_missing_or_repeated_host_is_400(self) -> None:
        sent: list[dict[str, Any]] = []

        async def app(scope: Any, receive: Any, send: Any) -> None:
            raise AssertionError("must not be reached")

        async def send(message: dict[str, Any]) -> None:
            sent.append(message)

        guard = HostOriginGuard(app, allowed_hosts=["localhost"], allowed_origins=[])
        for headers in ([], [(b"host", b"localhost"), (b"host", b"evil")]):
            sent.clear()
            scope = {"type": "http", "method": "GET", "headers": headers}
            asyncio.run(guard(scope, None, send))  # type: ignore[arg-type]
            assert sent[0]["status"] == 400


class TestOrigin:
    # Login is the reference non-GET: it is public, so a request that passes the Origin check
    # reaches the handler (401 invalid_credentials here) and one that fails it gets 403 first.
    LOGIN = "/api/v1/auth/login"
    BODY: ClassVar[dict[str, str]] = {"username": "nobody", "password": "wrong-password-x"}

    def passed(self, response: Any) -> bool:
        return bool(response.json() != {"error": "origin_refused"})

    def test_non_get_needs_an_allowed_origin(self, settings: ApiSettings) -> None:
        with raw_client(settings) as client:
            refused = client.post(self.LOGIN, json=self.BODY)  # no Origin, no Referer
            assert refused.status_code == 403 and not self.passed(refused)
            for origin in ("https://evil.example", "null", "http://127.0.0.1:9999", "file://"):
                response = client.post(self.LOGIN, json=self.BODY, headers={"Origin": origin})
                assert response.status_code == 403, origin
                assert response.json() == {"error": "origin_refused"}
            for origin in ("http://127.0.0.1:8000", "http://localhost:5173"):  # own / dev proxy
                ok = client.post(self.LOGIN, json=self.BODY, headers={"Origin": origin})
                assert self.passed(ok) and ok.status_code == 401, origin

    def test_same_origin_referer_is_accepted_when_origin_is_absent(
        self, settings: ApiSettings
    ) -> None:
        with raw_client(settings) as client:
            referer = {"Referer": "http://127.0.0.1:8000/runs"}
            assert self.passed(client.post(self.LOGIN, json=self.BODY, headers=referer))
            evil = {"Referer": "https://evil.example/x"}
            bad = client.post(self.LOGIN, json=self.BODY, headers=evil)
            assert bad.status_code == 403 and not self.passed(bad)

    def test_get_needs_no_origin(self, settings: ApiSettings) -> None:
        with raw_client(settings) as client:
            assert client.get("/api/v1/auth/status").status_code == 200

    def test_origin_is_checked_before_authentication(self, client: TestClient) -> None:
        # A signed-in browser on another origin still cannot write (defence in depth for CSRF).
        response = client.post("/api/v1/ingest", headers={"Origin": "https://evil.example"})
        assert response.status_code == 403 and response.json() == {"error": "origin_refused"}
        assert client.post("/api/v1/ingest").status_code == 200  # same client, its own origin

    def test_behind_proxy_accepts_only_the_public_origin(self, settings: ApiSettings) -> None:
        proxied = replace(settings, public_origin="https://techi.example.org",
                          allowed_hosts=("techi.example.org",))  # fmt: skip
        with raw_client(proxied, base_url="https://techi.example.org", behind_proxy=True) as client:
            public = {"Origin": "https://techi.example.org"}
            assert self.passed(client.post(self.LOGIN, json=self.BODY, headers=public))
            for origin in ("http://localhost:5173", "http://127.0.0.1:8000",
                           "http://techi.example.org"):  # fmt: skip
                response = client.post(self.LOGIN, json=self.BODY, headers={"Origin": origin})
                assert response.status_code == 403, origin

    @pytest.mark.parametrize(
        ("value", "origin"),
        [("https://a.example/x?y", "https://a.example"), ("http://[::1]:8000", "http://[::1]:8000"),
         ("null", None), ("ftp://a.example", None), ("http://", None), ("http://a:99999", None)],
    )  # fmt: skip
    def test_origin_parsing(self, value: str, origin: str | None) -> None:
        assert origin_of(value) == origin


class TestDocsAndLiveness:
    def test_docs_are_off_by_default(self, settings: ApiSettings) -> None:
        with raw_client(settings) as client:
            for path in ("/api/v1/docs", "/api/v1/openapi.json", "/api/v1/redoc", "/docs"):
                assert client.get(path).status_code == 404, path

    def test_docs_can_be_enabled_on_loopback_and_need_a_session(
        self, settings: ApiSettings, make_client: Any
    ) -> None:
        with raw_client(replace(settings, enable_docs=True)) as anonymous:
            for path in ("/api/v1/openapi.json", "/api/v1/docs"):
                assert anonymous.get(path).status_code == 401, path
        client = make_client(enable_docs=True)
        assert client.get("/api/v1/openapi.json").status_code == 200
        docs = client.get("/api/v1/docs")
        assert docs.status_code == 200
        # The CSP is not relaxed for the CDN-hosted Swagger assets (ADR-0015 §8).
        assert "script-src 'self'" in docs.headers["content-security-policy"]

    def test_livez_is_exactly_ok(self, settings: ApiSettings) -> None:
        with raw_client(settings) as client:
            response = client.get("/api/v1/livez")
        assert response.status_code == 200 and response.json() == {"status": "ok"}
        assert response.text == '{"status":"ok"}'

    def test_validation_errors_do_not_echo_input(self, client: TestClient) -> None:
        secret = "sk-echo-check-000000000000"
        response = client.put("/api/v1/settings/preferences", json={"instruments": secret})
        assert response.status_code == 422
        assert secret not in response.text and "input" not in response.json()["detail"][0]


class TestProxyTrust:
    """T-PROXY-01: forwarded headers only from the exact trusted proxy address."""

    def whoami(self, settings: ApiSettings, peer: str) -> dict[str, Any]:
        app = create_app(settings)

        @app.get("/_whoami")  # outside /api: this probe route needs no session
        async def whoami(request: Request) -> dict[str, Any]:
            return {"client": request.client.host if request.client else None,
                    "scheme": request.url.scheme}  # fmt: skip

        with TestClient(app, base_url="http://127.0.0.1:8000", client=(peer, 40000)) as client:
            return client.get("/_whoami", headers={
                "X-Forwarded-For": "1.2.3.4", "X-Forwarded-Proto": "https"}).json()  # fmt: skip

    def test_direct_peer_headers_are_ignored(self, settings: ApiSettings) -> None:
        assert self.whoami(settings, "127.0.0.1") == {"client": "127.0.0.1", "scheme": "http"}
        trusted = replace(settings, trusted_proxies=("10.77.1.2",))
        assert self.whoami(trusted, "10.77.1.3") == {"client": "10.77.1.3", "scheme": "http"}

    def test_trusted_proxy_supplies_client_and_scheme(self, settings: ApiSettings) -> None:
        trusted = replace(settings, trusted_proxies=("10.77.1.2",))
        assert self.whoami(trusted, "10.77.1.2") == {"client": "1.2.3.4", "scheme": "https"}

    @pytest.mark.parametrize("value", ["*", "10.0.0.0/8", "proxy.local", "10.0.0.1,*"])
    def test_wildcards_subnets_and_names_are_refused(self, value: str) -> None:
        with pytest.raises(SettingsError):
            ApiSettings.from_env({"MAQ_HOME": "/tmp", "MAQ_API_TRUSTED_PROXIES": value})


class TestSettings:
    @pytest.mark.parametrize("value", ["*", "*.example.org", "example.org:443", "a/b"])
    def test_allowed_hosts_must_be_exact(self, value: str) -> None:
        with pytest.raises(SettingsError):
            ApiSettings.from_env({"MAQ_HOME": "/tmp", "MAQ_API_ALLOWED_HOSTS": value})

    @pytest.mark.parametrize("value", ["https://a.example/path", "*", "ftp://x", "https://u@a"])
    def test_public_origin_must_be_an_origin(self, value: str) -> None:
        with pytest.raises(SettingsError):
            ApiSettings.from_env({"MAQ_HOME": "/tmp", "MAQ_API_PUBLIC_ORIGIN": value})

    def test_cors_is_empty_by_default_and_origins_normalized(self) -> None:
        settings = ApiSettings.from_env({"MAQ_HOME": "/tmp"})
        assert settings.cors_origins == () and settings.enable_docs is False
        assert (
            normalize_origin("HTTPS://Techi.Example.org:443/", "x")
            == "https://techi.example.org:443"
        )

    def test_secrets_are_not_in_repr(self, tmp_path: Path) -> None:
        url = "postgresql+psycopg://maq:db-password-value@db/maq"
        settings = ApiSettings.from_env({"MAQ_HOME": str(tmp_path), "MAQ_API_DATABASE_URL": url,
                                         "MAQ_GATEWAY_TOKEN": "gw-token-value"})  # fmt: skip
        assert "db-password-value" not in repr(settings) and "gw-token-value" not in repr(settings)
        assert settings.secrets_from_env == ["MAQ_API_DATABASE_URL", "MAQ_GATEWAY_TOKEN"]


class TestSecretFiles:
    """T-SEC-C03: every *_FILE fails closed, with no fallback to the environment."""

    NAMES = ("MAQ_GATEWAY_TOKEN", "MAQ_API_DATABASE_URL")

    @pytest.mark.parametrize("name", NAMES)
    def test_value_is_read_from_the_file(self, tmp_path: Path, name: str) -> None:
        path = tmp_path / "secret"
        path.write_text("value-from-file\n", encoding="utf-8")
        found = secret_setting({f"{name}_FILE": str(path)}, name)
        assert found.value == "value-from-file" and found.source == "file"

    @pytest.mark.parametrize("name", NAMES)
    def test_missing_file_fails_closed_without_env_fallback(
        self, tmp_path: Path, name: str
    ) -> None:
        env = {"MAQ_HOME": str(tmp_path), f"{name}_FILE": str(tmp_path / "missing")}
        with pytest.raises(SettingsError, match="cannot be read"):
            ApiSettings.from_env(env)
        with pytest.raises(SettingsError, match="both"):  # env present too: never a fallback
            ApiSettings.from_env({**env, name: "from-env"})

    @pytest.mark.parametrize(
        ("content", "message"),
        [(b"", "empty"), (b"\n", "empty"), (b"a\nb\n", "single line"), (b"\xff\xfe", "UTF-8"),
         (b"x" * 70_000, "larger")],
    )  # fmt: skip
    def test_bad_files_are_refused(self, tmp_path: Path, content: bytes, message: str) -> None:
        path = tmp_path / "secret"
        path.write_bytes(content)
        with pytest.raises(SettingsError, match=message):
            secret_setting({"MAQ_GATEWAY_TOKEN_FILE": str(path)}, "MAQ_GATEWAY_TOKEN")

    def test_directory_and_empty_setting_are_refused(self, tmp_path: Path) -> None:
        with pytest.raises(SettingsError, match="regular file"):
            secret_setting({"X_FILE": str(tmp_path)}, "X")
        with pytest.raises(SettingsError, match="empty"):
            secret_setting({"X_FILE": " "}, "X")

    def test_cli_refuses_to_start_on_a_bad_secret_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("MAQ_HOME", str(tmp_path))
        monkeypatch.setenv("MAQ_GATEWAY_TOKEN_FILE", str(tmp_path / "nope"))
        assert cli.main(["db", "current"]) == 2
        assert "configuration refused" in capsys.readouterr().err


class TestBindPolicy:
    """T-AUTH-15/16 and D-42."""

    def proxied(self, settings: ApiSettings, **overrides: Any) -> ApiSettings:
        base = replace(settings, allowed_hosts=("techi.example.org",), allowed_hosts_configured=True,
                       trusted_proxies=("10.77.1.2",), public_origin="https://techi.example.org",
                       secret_sources={})  # fmt: skip
        return replace(base, **overrides)

    def test_loopback_is_allowed_by_default(self, settings: ApiSettings) -> None:
        assert cli.serve_refusals(settings, host="127.0.0.1", behind_proxy=False, workers=1) == []
        assert is_loopback_host("::1") and is_loopback_host("localhost")
        assert not is_loopback_host("0.0.0.0") and not is_loopback_host("192.168.1.5")

    @pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.5", "techi.example.org"])
    def test_non_loopback_without_behind_proxy_is_refused(
        self, settings: ApiSettings, host: str
    ) -> None:
        reasons = cli.serve_refusals(settings, host=host, behind_proxy=False, workers=1)
        assert any("needs --behind-proxy" in r for r in reasons)

    def test_more_than_one_worker_is_refused(self, settings: ApiSettings) -> None:
        reasons = cli.serve_refusals(settings, host="127.0.0.1", behind_proxy=False, workers=2)
        assert any("--workers" in r for r in reasons)

    @pytest.mark.parametrize(
        ("overrides", "fragment"),
        [({"allowed_hosts_configured": False}, "MAQ_API_ALLOWED_HOSTS"),
         ({"trusted_proxies": ()}, "MAQ_API_TRUSTED_PROXIES"),
         ({"public_origin": None}, "MAQ_API_PUBLIC_ORIGIN"),
         ({"enable_docs": True}, "MAQ_API_ENABLE_DOCS"),
         ({"secret_sources": {"MAQ_GATEWAY_TOKEN": "env"}}, "use *_FILE")],
    )  # fmt: skip
    def test_behind_proxy_preconditions(self, settings: ApiSettings, overrides: dict[str, Any],
                                        fragment: str) -> None:  # fmt: skip
        reasons = cli.serve_refusals(self.proxied(settings, **overrides), host="0.0.0.0",
                                     behind_proxy=True, workers=1)  # fmt: skip
        assert any(fragment in r for r in reasons), reasons

    @pytest.mark.parametrize("network", ["0.0.0.0/0", "::/0", "8.8.8.0/24", "10.0.0.0/7",
                                         "100.64.0.0/10", "2a01:4f8::/32"])  # fmt: skip
    def test_behind_proxy_refuses_public_admin_networks(self, settings: ApiSettings,
                                                        network: str) -> None:  # fmt: skip
        reasons = cli.serve_refusals(self.proxied(settings, admin_networks=(network,)),
                                     host="0.0.0.0", behind_proxy=True, workers=1)  # fmt: skip
        assert any("not a private network" in r and network in r for r in reasons), reasons

    @pytest.mark.parametrize("network", ["10.77.0.0/24", "172.30.0.1/32", "192.168.8.0/24",
                                         "fd00:77::/64", "127.0.0.1/32"])  # fmt: skip
    def test_private_admin_networks_are_accepted(self, settings: ApiSettings,
                                                 network: str) -> None:  # fmt: skip
        reasons = cli.serve_refusals(self.proxied(settings, admin_networks=(network,)),
                                     host="0.0.0.0", behind_proxy=True, workers=1)  # fmt: skip
        assert not any("not a private network" in r for r in reasons), reasons
        # loopback serve never applies the rule (no proxy, no remote enrolment)
        assert (
            cli.serve_refusals(
                replace(settings, admin_networks=("0.0.0.0/0",)),
                host="127.0.0.1",
                behind_proxy=False,
                workers=1,
            )
            == []
        )

    def test_behind_proxy_refuses_without_an_enrolled_admin(self, settings: ApiSettings) -> None:
        reasons = cli.serve_refusals(self.proxied(settings), host="0.0.0.0", behind_proxy=True,
                                     workers=1)  # fmt: skip
        assert any("operator" in r for r in reasons), reasons

    def test_cli_exit_code(self, project: Path, monkeypatch: pytest.MonkeyPatch,
                           capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
        assert cli.main(["serve", "--host", "0.0.0.0"]) == 2
        assert "needs --behind-proxy" in capsys.readouterr().err

    def test_port_option_reaches_the_origin_check(self, settings: ApiSettings,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        # Windows W-7 (2026-11-15): `serve --port 8765` served on 8765, but the app factory
        # re-read MAQ_API_PORT (unset -> 8000), so the guard allowed only :8000 origins and the
        # sign-in POST got 403 origin_refused.
        import uvicorn

        calls: list[dict[str, Any]] = []
        monkeypatch.setattr(uvicorn, "run", lambda *_a, **kw: calls.append(kw))
        monkeypatch.delenv("MAQ_API_PORT", raising=False)
        assert cli.main(["serve", "--host", "127.0.0.1", "--port", "8765"]) == 0
        assert calls[0]["port"] == 8765
        served = replace(settings, port=ApiSettings.from_env().port)  # what create_app reads
        with raw_client(served, base_url="http://127.0.0.1:8765") as client:
            response = client.post(TestOrigin.LOGIN, json=TestOrigin.BODY,
                                   headers={"Origin": "http://127.0.0.1:8765"})  # fmt: skip
            assert response.json() != {"error": "origin_refused"}, response.json()

    @pytest.mark.parametrize("port", ["0", "65536"])
    def test_port_out_of_range_is_refused(self, project: Path, port: str,
                                          monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
        import uvicorn

        monkeypatch.setattr(uvicorn, "run", lambda *_a, **_kw: pytest.fail("must not start"))
        assert cli.main(["serve", "--port", port]) == 2
        assert "outside 1-65535" in capsys.readouterr().err


def app_routes(app: Any) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()

    def walk(routes: Any) -> None:
        for route in routes:
            nested = getattr(route, "effective_candidates", None)
            if callable(nested):  # FastAPI >= 0.16x keeps included routers nested
                walk(nested())
                continue
            path = getattr(route, "path", "")
            for method in set(getattr(route, "methods", None) or ()) - {"HEAD"}:
                if path.startswith("/api/v1"):
                    found.add((method, path))

    walk(app.routes)
    return found


class TestRouteClassification:
    def test_every_route_is_public_or_classified(self, make_client: Any) -> None:
        found = app_routes(make_client(enable_docs=True).app)
        assert len(found) > 30
        known = set(ROUTE_PERMISSIONS) | PUBLIC_ROUTES | ENROLMENT_ROUTES
        assert {r for r in found if r not in known} == set()
        assert known - found == set(), "classified routes that no longer exist"

    def test_public_list_is_exact(self) -> None:
        assert {
            ("GET", "/api/v1/livez"), ("GET", "/api/v1/auth/status"),
            ("POST", "/api/v1/auth/login"), ("POST", "/api/v1/auth/totp"),
            # OD-36 A (ADR-0015 amendment "Passkeys")
            ("POST", "/api/v1/auth/passkey/options"), ("POST", "/api/v1/auth/passkey/verify"),
        } == PUBLIC_ROUTES  # fmt: skip

    def test_get_handlers_are_read_only(self) -> None:
        for (method, path), permission in ROUTE_PERMISSIONS.items():
            if method == "GET":
                assert permission == "read", path

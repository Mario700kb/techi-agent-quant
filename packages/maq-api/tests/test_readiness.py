"""R5-B2: no SQLite fallback in cloud mode, readiness separate from liveness, safe DB failures."""

from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api import cli
from maq_api.app import create_app
from maq_api.readiness import check_readiness
from maq_api.secret_files import SettingsError
from maq_api.settings import ApiSettings

SECRET = "pw-R5B2-never-printed"  # gitleaks:allow (synthetic)
# Nothing listens on port 1 of the loopback address: a refused connection, immediately.
UNREACHABLE = f"postgresql+psycopg://techi:{SECRET}@127.0.0.1:1/techi"


@pytest.fixture
def psycopg_driver() -> None:
    """R5-F F2: tests that need the PostgreSQL driver (not a server).

    They skip where the driver is not installed (the plain CI test jobs run `uv sync` without
    the `postgres` extra), but in the PostgreSQL job (MAQ_TEST_POSTGRES_URL set, extra
    installed) a missing driver is a FAILURE, never a skip.
    """
    try:
        import psycopg  # noqa: F401
    except ImportError:
        if os.environ.get("MAQ_TEST_POSTGRES_URL"):
            pytest.fail("psycopg is missing in the PostgreSQL job (uv sync --extra postgres)")
        pytest.skip("psycopg not installed here; runs in the PostgreSQL job")


def env(project: Path, **extra: str) -> dict[str, str]:
    return {"MAQ_HOME": str(project), **extra}


class TestRequirePostgres:
    def test_local_default_is_unchanged(self, project: Path) -> None:
        settings = ApiSettings.from_env(env(project))
        assert settings.database_kind == "sqlite" and not settings.database_url_configured

    def test_missing_url_is_refused(self, project: Path) -> None:
        with pytest.raises(SettingsError, match="no SQLite fallback"):
            ApiSettings.from_env(env(project, MAQ_API_REQUIRE_POSTGRES="1"))

    def test_sqlite_url_is_refused(self, project: Path) -> None:
        url = f"sqlite:///{project / 'x.db'}"
        with pytest.raises(SettingsError, match="not PostgreSQL"):
            ApiSettings.from_env(env(project, MAQ_API_REQUIRE_POSTGRES="1",
                                     MAQ_API_DATABASE_URL=url))  # fmt: skip

    def test_postgres_url_is_accepted(self, project: Path, tmp_path: Path) -> None:
        secret = tmp_path / "db_password"
        secret.write_text(SECRET)
        settings = ApiSettings.from_env(env(
            project, MAQ_API_REQUIRE_POSTGRES="1",
            MAQ_API_DATABASE_URL="postgresql+psycopg://techi@postgres:5432/techi",
            MAQ_API_DATABASE_PASSWORD_FILE=str(secret),
        ))  # fmt: skip
        assert settings.database_kind == "postgresql" and settings.database_url_configured
        assert SECRET not in repr(settings)

    @pytest.mark.parametrize(
        "url", [f"postgresql+psycopg://u:{SECRET}@h:notaport/db", f"not a url {SECRET}"]
    )
    def test_invalid_url_is_a_settings_error_without_the_url(self, project: Path, url: str) -> None:
        with pytest.raises(SettingsError) as error:
            ApiSettings.from_env(env(project, MAQ_API_DATABASE_URL=url))
        assert SECRET not in str(error.value) and "MAQ_API_DATABASE_URL" in str(error.value)

    def test_connect_timeout_is_bounded(self, project: Path) -> None:
        assert ApiSettings.from_env(env(project)).db_connect_timeout == 5
        settings = ApiSettings.from_env(env(project, MAQ_API_DB_CONNECT_TIMEOUT="999"))
        assert settings.db_connect_timeout == 60

    def test_cli_refuses_and_exits_2(self, project: Path, monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
        monkeypatch.setenv("MAQ_API_REQUIRE_POSTGRES", "1")
        assert cli.main(["db", "current"]) == 2
        assert "no SQLite fallback" in capsys.readouterr().err


class TestServeBehindProxy:
    def proxied(self, settings: ApiSettings, **overrides: Any) -> ApiSettings:
        base = replace(settings, allowed_hosts=("techi.example.org",), allowed_hosts_configured=True,
                       trusted_proxies=("10.77.1.2",), public_origin="https://techi.example.org",
                       secret_sources={})  # fmt: skip
        return replace(base, **overrides)

    def test_sqlite_default_is_refused(self, settings: ApiSettings) -> None:
        reasons = cli.serve_refusals(self.proxied(settings, database_url_configured=False),
                                     host="0.0.0.0", behind_proxy=True, workers=1)  # fmt: skip
        assert any("no SQLite fallback" in r for r in reasons), reasons

    def test_configured_sqlite_is_refused(self, settings: ApiSettings) -> None:
        reasons = cli.serve_refusals(self.proxied(settings, database_url_configured=True),
                                     host="0.0.0.0", behind_proxy=True, workers=1)  # fmt: skip
        assert any("must be PostgreSQL" in r for r in reasons), reasons

    def test_loopback_serve_keeps_sqlite(self, settings: ApiSettings) -> None:
        assert cli.serve_refusals(settings, host="127.0.0.1", behind_proxy=False, workers=1) == []


class TestReadiness:
    def test_ready_after_upgrade(self, settings: ApiSettings) -> None:
        from maq_api.db.session import Database

        missing = check_readiness(settings, check_auth=False)
        assert missing.checks["database"].detail.startswith("missing:")  # nothing created
        import sqlite3

        from sqlalchemy.engine import make_url

        sqlite3.connect(make_url(settings.database_url).database).close()  # an empty DB file
        before = check_readiness(settings, check_auth=False)
        assert not before.ready and before.checks["schema"].detail.startswith("mismatch")
        database = Database(settings.database_url)
        database.upgrade()
        database.dispose()
        after = check_readiness(settings, check_auth=False)
        assert after.ready, after.as_dict()
        assert after.checks["schema"].data["current"] == after.checks["schema"].data["head"]

    def test_auth_is_part_of_readiness(self, settings: ApiSettings) -> None:
        from maq_api.db.session import Database

        database = Database(settings.database_url)
        database.upgrade()
        database.dispose()
        report = check_readiness(settings)
        assert not report.ready and not report.checks["auth"].ok
        assert "admin" in report.checks["auth"].detail

    def test_require_postgres_reports_sqlite(self, settings: ApiSettings) -> None:
        report = check_readiness(settings, require_postgres=True)
        assert not report.ready
        assert report.checks["database"].detail.startswith("not_configured")
        configured = check_readiness(replace(settings, database_url_configured=True),
                                     require_postgres=True)  # fmt: skip
        assert configured.checks["database"].detail.startswith("wrong_backend")

    def test_unavailable_database_is_reported_quickly_and_without_secrets(
        self, settings: ApiSettings, psycopg_driver: None
    ) -> None:
        down = replace(settings, database_url=UNREACHABLE, database_url_configured=True,
                       db_connect_timeout=2)  # fmt: skip
        start = time.monotonic()
        report = check_readiness(down, require_postgres=True)
        assert time.monotonic() - start < 15
        assert not report.ready
        # exact: a refused TCP connection, never a missing driver (R5-F F2)
        assert report.checks["database"].detail == "unavailable: OperationalError"
        assert report.checks["schema"].detail.startswith("skipped")
        text = json.dumps(report.as_dict())
        assert SECRET not in text and "127.0.0.1" not in text

    def test_cli_exit_codes_and_json(self, project: Path, settings: ApiSettings,
                                     capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
        assert cli.main(["ready", "--json", "--no-auth"]) == 1
        body = json.loads(capsys.readouterr().out)
        assert body["ready"] is False and body["checks"]["schema"]["ok"] is False
        assert cli.main(["db", "upgrade"]) == 0
        capsys.readouterr()
        assert cli.main(["ready", "--json", "--no-auth"]) == 0
        assert json.loads(capsys.readouterr().out)["ready"] is True
        assert cli.main(["ready", "--no-auth", "--require-postgres"]) == 1
        assert "NOT READY" in capsys.readouterr().out

    def test_cli_with_unreachable_postgres(self, project: Path, psycopg_driver: None,
                                           monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
        monkeypatch.setenv("MAQ_API_DATABASE_URL", UNREACHABLE)
        monkeypatch.setenv("MAQ_API_DB_CONNECT_TIMEOUT", "2")
        assert cli.main(["ready", "--json"]) == 1
        out = capsys.readouterr()
        assert SECRET not in out.out + out.err
        database = json.loads(out.out)["checks"]["database"]
        assert database["ok"] is False and database["detail"] == "unavailable: OperationalError"


class TestStartup:
    def test_api_refuses_to_start_when_the_database_is_unavailable(
        self, settings: ApiSettings, caplog: pytest.LogCaptureFixture, psycopg_driver: None
    ) -> None:
        down = replace(settings, database_url=UNREACHABLE, database_url_configured=True,
                       db_connect_timeout=2, auto_migrate=False)  # fmt: skip
        app = create_app(down)
        with pytest.raises(Exception) as error, TestClient(app):
            pass
        assert SECRET not in str(error.value)
        assert SECRET not in caplog.text

    def test_api_refuses_an_old_schema(self, settings: ApiSettings) -> None:
        app = create_app(replace(settings, auto_migrate=False))
        with pytest.raises(RuntimeError, match="run `maq-api db upgrade`"), TestClient(app):
            pass


@pytest.mark.skipif(not os.environ.get("MAQ_TEST_POSTGRES_URL"),
                    reason="needs MAQ_TEST_POSTGRES_URL (a throw-away *_test database)")  # fmt: skip
def test_readiness_on_postgresql(settings: ApiSettings) -> None:
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    from maq_api.db.session import Database

    url = os.environ["MAQ_TEST_POSTGRES_URL"]
    assert (make_url(url).database or "").endswith("_test")  # never a real database
    pg = replace(settings, database_url=url, database_url_configured=True)
    database = Database(url)
    with database.engine.begin() as connection:  # same reset as test_db_copy.py
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    database.upgrade()
    database.dispose()
    report = check_readiness(pg, require_postgres=True, check_auth=False)
    assert report.ready, report.as_dict()
    assert report.checks["database"].data["backend"] == "postgresql"


def test_an_engine_that_cannot_be_created_is_a_report(
    settings: ApiSettings, tmp_path: Path
) -> None:
    # Found on the real image (R5-B4 build): with no DB URL and no state volume the SQLite
    # default points below a dangling /app/logs symlink and Database() itself raised.
    blocker = tmp_path / "file"
    blocker.write_text("x")
    broken = replace(settings, database_url=f"sqlite:///{blocker}/sub/x.db")
    report = check_readiness(broken, check_auth=True)
    assert not report.ready
    # a report either way (R5-D: a missing file is now reported before any engine exists)
    assert report.checks["database"].detail.startswith(("unavailable: ", "missing:"))
    assert report.checks["auth"].detail.startswith("skipped")


def test_database_errors_hide_bound_parameters(tmp_path: Path) -> None:
    """R5-D P2-6: an SQL error must not echo bound values (e.g. a session-token hash)."""
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from maq_api.db.session import Database

    database = Database(f"sqlite:///{tmp_path / 'p.db'}")
    try:
        with database.engine.begin() as connection:
            connection.execute(text("CREATE TABLE t (k TEXT PRIMARY KEY)"))
            connection.execute(text("INSERT INTO t VALUES (:k)"), {"k": SECRET})
        with pytest.raises(IntegrityError) as error, database.engine.begin() as connection:
            connection.execute(text("INSERT INTO t VALUES (:k)"), {"k": SECRET})
        assert SECRET not in str(error.value)
        assert "hidden due to hide_parameters" in str(error.value)
    finally:
        database.dispose()


def test_readiness_never_creates_a_sqlite_file(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """R5-D P3-1: before, `ready` created an empty techi_dashboard.db and called it reachable."""
    database = project / "logs" / "techi_dashboard.db"
    assert not database.exists()
    assert cli.main(["ready", "--json", "--no-auth"]) == 1
    body = json.loads(capsys.readouterr().out)
    assert body["checks"]["database"]["detail"].startswith("missing:")
    assert not database.exists()


@pytest.mark.skipif(not os.environ.get("MAQ_TEST_POSTGRES_URL"),
                    reason="needs MAQ_TEST_POSTGRES_URL (a throw-away *_test database)")  # fmt: skip
def test_serve_behind_proxy_has_no_refusal_on_postgresql(settings: ApiSettings) -> None:
    """R5-D P3-2: the positive case the narrowed test_auth assertion no longer covers."""
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    from maq_api.db.session import Database
    from maq_api.security.auth import AuthService
    from tests.auth_support import PASSWORD, USERNAME

    url = os.environ["MAQ_TEST_POSTGRES_URL"]
    assert (make_url(url).database or "").endswith("_test")
    database = Database(url)
    with database.engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    database.upgrade()
    service = AuthService(kek_file=settings.kek_file, session_key=b"k" * 32)
    with database.session() as db:
        service.create_admin(db, USERNAME, PASSWORD)  # inside its enrolment window
    service.close()
    database.dispose()
    proxied = replace(settings, database_url=url, database_url_configured=True,
                      allowed_hosts=("techi.example.org",), allowed_hosts_configured=True,
                      trusted_proxies=("10.77.1.2",), public_origin="https://techi.example.org",
                      secret_sources={}, session_key="k" * 32)  # fmt: skip
    windows = "the KEK file mode cannot be checked on Windows (ADR-0015 §10)"
    reasons = cli.serve_refusals(proxied, host="0.0.0.0", behind_proxy=True, workers=1)
    assert [r for r in reasons if r != windows] == []
    report = check_readiness(proxied, require_postgres=True)
    assert report.ready, report.as_dict()


def test_a_missing_driver_is_not_reported_as_an_unavailable_database(
    settings: ApiSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5-F F2 regression: runs everywhere, with or without psycopg installed."""
    import sys

    monkeypatch.setitem(sys.modules, "psycopg", None)  # `import psycopg` now raises ImportError
    down = replace(settings, database_url=UNREACHABLE, database_url_configured=True)
    report = check_readiness(down, require_postgres=True)
    detail = report.checks["database"].detail
    assert detail.startswith("driver_missing: ") and "unavailable" not in detail
    assert not report.ready and SECRET not in json.dumps(report.as_dict())
    with pytest.raises(ImportError):  # start-up is not softened: it still fails closed
        create_app(replace(down, auto_migrate=False))

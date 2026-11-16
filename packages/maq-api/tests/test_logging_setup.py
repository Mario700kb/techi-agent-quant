"""R5-B3: structured logs carry UTC time, level, component and request id, and no secret."""

from __future__ import annotations

import io
import json
import logging
import logging.config
from typing import Any

import pytest

from maq_api import logging_setup
from maq_api.logging_setup import JsonFormatter, TextFormatter, redact_text

PW = "Sup3r-Secret-pw-R5B3"  # gitleaks:allow (synthetic)
TOKEN = "nvapi-ABCDEFGHIJKLMNOPQRSTUV123456"  # gitleaks:allow (synthetic)


def record(message: str, *args: Any, exc: BaseException | None = None,
           **extra: Any) -> logging.LogRecord:  # fmt: skip
    rec = logging.LogRecord("maq_api.test", logging.WARNING, __file__, 1, message, args,
                            (type(exc), exc, exc.__traceback__) if exc else None)  # fmt: skip
    for key, value in extra.items():
        setattr(rec, key, value)
    return rec


@pytest.mark.parametrize(
    "text",
    [
        f"postgresql+psycopg://techi:{PW}@postgres:5432/techi",
        f"Authorization: Bearer {PW}xyz",
        f"cookie: __Host-techi_session={PW}",
        f"password={PW}",
        f'{{"token": "{PW}"}}',
        f"MAQ_API_SESSION_KEY: {PW}",
        f"api_key='{PW}'",
        f"csrf_token={PW}&next=1",
        f"key is {TOKEN}",
        "AGE-SECRET-KEY-1QQPQZ5R4S9WWVX3J6Y6Z7K8L9M0N1P2Q3R4S5T6U7V8W9X0Y1Z2A3B4C5D6",
        f"otpauth://totp/TECHI:operator?secret={PW}&issuer=TECHI",
    ],
)
def test_secrets_are_redacted_from_text(text: str) -> None:
    out = redact_text(text)
    assert PW not in out and TOKEN not in out and "AGE-SECRET-KEY-1QQ" not in out, out
    assert "[redacted]" in out


@pytest.mark.parametrize("text", ["max_tokens=512", "input_tokens: 9", "revision 0004a",
                                  "GET /api/v1/health 200", "kek_v1 loaded"])  # fmt: skip
def test_ordinary_text_is_kept(text: str) -> None:
    assert redact_text(text) == text


def test_json_line_has_the_required_fields() -> None:
    token = logging_setup.request_id_var.set("req-0123456789ab")
    try:
        line = JsonFormatter().format(record("db at %s", "0004a", event="api_started"))
    finally:
        logging_setup.request_id_var.reset(token)
    body = json.loads(line)
    assert body["ts"].endswith("Z") and "T" in body["ts"]
    assert body["level"] == "WARNING" and body["component"] == "maq_api.test"
    assert body["message"] == "db at 0004a"
    assert body["request_id"] == "req-0123456789ab" and body["event"] == "api_started"


def test_extra_fields_and_exceptions_are_redacted() -> None:
    try:
        raise RuntimeError(f"could not connect to postgresql://u:{PW}@db/techi")
    except RuntimeError as error:
        rec = record("failed", exc=error, password=PW, url=f"https://u:{PW}@x", note=TOKEN)
    for formatter in (JsonFormatter(), TextFormatter()):
        line = formatter.format(rec)
        assert PW not in line and TOKEN not in line, line
    body = json.loads(JsonFormatter().format(rec))
    assert body["error"]["type"] == "RuntimeError" and "[redacted]" in body["error"]["message"]
    assert body["password"] == "[redacted]"


def test_logging_config_is_valid_and_silences_uvicorn_access() -> None:
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        logging.config.dictConfig(logging_setup.logging_config("json", "INFO"))
        assert logging.getLogger("uvicorn.access").propagate is False
        assert logging.getLogger("uvicorn.access").level == logging.CRITICAL
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
    finally:
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])


def test_format_and_level_from_the_environment() -> None:
    assert logging_setup.log_format({}) == "text"
    assert logging_setup.log_format({"MAQ_LOG_FORMAT": "JSON"}) == "json"
    assert logging_setup.log_level({"MAQ_LOG_LEVEL": "debug"}) == "DEBUG"
    assert logging_setup.log_level({"MAQ_LOG_LEVEL": "loud"}) == "INFO"


class TestRequestLogging:
    def lines(self, caplog: pytest.LogCaptureFixture) -> str:
        formatter = JsonFormatter()
        return "\n".join(formatter.format(r) for r in caplog.records)

    def test_request_id_header_and_access_log_without_query(
        self, make_client: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        client = make_client(authenticated=False)
        with caplog.at_level(logging.INFO, logger="maq_api.access"):
            response = client.get(f"/api/v1/health?token={PW}", headers={"X-Request-ID": "x"})
        assert response.status_code == 401
        rid = response.headers["x-request-id"]
        assert len(rid) == 16 and rid != "x"  # generated, never adopted from the client
        access = [r for r in caplog.records if r.name == "maq_api.access"]
        assert access and access[-1].path == "/api/v1/health" and access[-1].status == 401
        assert not hasattr(access[-1], "upstream_request_id")  # "x" is not a safe id shape
        assert PW not in self.lines(caplog)

    def test_sign_in_never_logs_the_password(self, make_client: Any,
                                             caplog: pytest.LogCaptureFixture) -> None:  # fmt: skip
        client = make_client(authenticated=False)
        with caplog.at_level(logging.DEBUG):
            client.post("/api/v1/auth/login", json={"username": "operator", "password": PW})
        assert PW not in self.lines(caplog) and PW not in caplog.text

    def test_lifecycle_events(self, settings: Any, caplog: pytest.LogCaptureFixture) -> None:
        from fastapi.testclient import TestClient

        from maq_api.app import create_app

        with (
            caplog.at_level(logging.INFO, logger="maq_api.lifecycle"),
            TestClient(create_app(settings), base_url="https://testserver"),
        ):
            pass
        events = [getattr(r, "event", None) for r in caplog.records
                  if r.name == "maq_api.lifecycle"]  # fmt: skip
        assert events == ["api_starting", "api_started", "api_stopping", "api_stopped"]

    def test_livez_is_quiet_at_info(self, make_client: Any,
                                    caplog: pytest.LogCaptureFixture) -> None:  # fmt: skip
        client = make_client(authenticated=False)
        with caplog.at_level(logging.INFO, logger="maq_api.access"):
            client.get("/api/v1/livez")
        assert not [r for r in caplog.records if r.name == "maq_api.access"]


def test_text_formatter_is_one_readable_line() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(TextFormatter())
    logger = logging.getLogger("maq_api.text_test")
    logger.addHandler(handler)
    logger.propagate = False
    try:
        logger.warning("hello %s", "world", extra={"event": "x"})
    finally:
        logger.removeHandler(handler)
    line = stream.getvalue().strip()
    assert "WARNING" in line and "maq_api.text_test: hello world event=x" in line

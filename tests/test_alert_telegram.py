"""AQ #14: the Telegram channel of techi-alert keeps the rules of the mail channel: once per alert, verified TLS,
no secret in any output. The Bot API is an in-process HTTPS fake on 127.0.0.1 with a synthetic CA."""

from __future__ import annotations

import http.server
import json
import ssl
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from deploy.techi_ops import alerting, telegram
from deploy.techi_ops.monitor import OutboxNotifier
from tests.markers import posix_only
from tests.test_alert_mail import NOW, ROOT, alert, drain, pki, states, write_outbox

__all__ = ["pki"]  # the fixture
pytestmark = posix_only

TOKEN = "123456789:" + "synthetic-test-token-not-a-secret-00"
CHAT = 424242


class Api(http.server.ThreadingHTTPServer):
    replies: list[int]
    sent: list[dict[str, Any]]
    paths: list[str]
    updates: list[dict[str, Any]]


class Handler(http.server.BaseHTTPRequestHandler):
    server: Api
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.paths.append(self.path)
        status = self.server.replies.pop(0) if self.server.replies else 200
        if status == 0:  # the connection breaks before the answer
            self.close_connection = True
            self.connection.close()
            return
        if self.path.endswith("/sendMessage") and status == 200:
            self.server.sent.append(body)
        result = self.server.updates if self.path.endswith("/getUpdates") else {}
        # a real refusal may echo what was sent: it must never be repeated
        data = json.dumps(
            {"ok": status == 200, "result": result, "description": self.path}
        ).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args: Any) -> None:
        pass


@pytest.fixture
def api(pki: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> Iterator[Api]:
    server = Api(("127.0.0.1", 0), Handler)
    server.replies, server.sent, server.paths, server.updates = [], [], [], []
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pki["cert"], pki["key"])
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(telegram, "API", ("127.0.0.1", server.server_address[1]))
    trusted = ssl.create_default_context(cafile=str(pki["ca"]))
    monkeypatch.setattr(alerting, "tls_context", lambda _config: trusted)
    yield server
    server.shutdown()
    server.server_close()


def write_config(tmp_path: Path, token: str = TOKEN, **change: Any) -> Path:
    credential = tmp_path / "bot-token"
    credential.write_text(token + "\n")
    credential.chmod(0o600)
    path = tmp_path / "alert-telegram.json"
    path.write_text(json.dumps({"format": "techi-alert-telegram/1", "chat_id": CHAT,
                                "credential_file": str(credential), "timeout_seconds": 5, **change}))  # fmt: skip
    path.chmod(0o644)
    return path


def test_each_alert_reaches_the_chat_once(tmp_path: Path, api: Api) -> None:
    config = write_config(tmp_path)
    write_outbox(tmp_path / "alerts.jsonl", alert(9), alert(5, "backup", "crit"))
    assert drain(tmp_path, config) == 0 and api.paths == []  # a dry run opens no connection
    assert drain(tmp_path, config, "--execute") == 0
    assert [m["chat_id"] for m in api.sent] == [CHAT, CHAT]
    assert "backup: ok -> CRIT" in api.sent[1]["text"] and "backup detail" in api.sent[1]["text"]
    assert drain(tmp_path, config, "--execute") == 0 and len(api.sent) == 2
    assert [s for _, s in states(tmp_path)] == ["sending", "delivered"] * 2


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_refusal_keeps_the_alert_for_the_next_run(tmp_path: Path, api: Api, status: int) -> None:
    config = write_config(tmp_path)
    write_outbox(tmp_path / "alerts.jsonl", alert(9), alert(5))
    api.replies = [status]
    assert drain(tmp_path, config, "--execute") == 1 and len(api.paths) == 1
    assert drain(tmp_path, config, "--execute") == 0 and len(api.sent) == 2


@pytest.mark.parametrize("status", [400, 413])
def test_a_message_telegram_refuses_goes_out_short_and_never_holds_back_the_next(
    tmp_path: Path, api: Api, status: int
) -> None:
    config = write_config(tmp_path)
    write_outbox(tmp_path / "alerts.jsonl", alert(9, "backup\ud800", "crit"), alert(5, "disk"))
    api.replies = [status]
    assert drain(tmp_path, config, "--execute") == 0 and len(api.paths) == 3
    assert "backup: ok -> CRIT" in api.sent[0]["text"] and "backup detail" not in api.sent[0]["text"]
    assert "disk detail" in api.sent[1]["text"]
    assert drain(tmp_path, config, "--execute") == 0 and len(api.sent) == 2


def test_a_refused_short_form_means_the_chat_so_every_alert_stays_pending(tmp_path: Path, api: Api) -> None:
    config = write_config(tmp_path)
    write_outbox(tmp_path / "alerts.jsonl", alert(9), alert(5))
    api.replies = [400, 400]
    assert drain(tmp_path, config, "--execute") == 1 and len(api.paths) == 2 and api.sent == []
    assert drain(tmp_path, config, "--execute") == 0 and len(api.sent) == 2


def test_a_critical_alert_outlives_an_outage_of_more_than_a_day(tmp_path: Path, api: Api) -> None:
    config, hour = write_config(tmp_path), 60
    write_outbox(tmp_path / "alerts.jsonl",
                 alert(50 * hour, "backup", "crit"), alert(40 * hour, "disk", "crit"),
                 {**alert(49 * hour, "backup", "crit"), "reminder": True},
                 alert(39 * hour, "disk", "ok"), alert(38 * hour, "memory", "warn"))  # fmt: skip
    assert drain(tmp_path, config, "--execute") == 0
    assert [m["text"].splitlines()[1] for m in api.sent] == ["backup detail"]  # once, although it is still critical
    assert drain(tmp_path, config, "--execute") == 0 and len(api.sent) == 1


def test_missed_reminders_arrive_as_one(tmp_path: Path, api: Api) -> None:
    config = write_config(tmp_path)
    reminder = {**alert(0, "backup", "crit"), "reminder": True}
    write_outbox(tmp_path / "alerts.jsonl", alert(800, "backup", "crit"),
                 *({**reminder, "detail": f"reminder {n}"} for n in range(3)))  # fmt: skip
    assert drain(tmp_path, config, "--execute") == 0
    assert [m["text"].splitlines()[1] for m in api.sent] == ["backup detail", "reminder 2"]


def test_an_interrupted_write_costs_at_most_its_own_line_and_is_reported(tmp_path: Path, api: Api) -> None:
    config, outbox = write_config(tmp_path), tmp_path / "alerts.jsonl"
    outbox.write_text('{"check": "disk", "to": "wa')
    OutboxNotifier(outbox).send(alert(1, "backup", "crit"))
    assert drain(tmp_path, config, "--execute") == 0
    assert "alert_outbox: ok -> WARN" in api.sent[0]["text"] and "line 1 " in api.sent[0]["text"]
    assert "backup: ok -> CRIT" in api.sent[1]["text"]
    assert drain(tmp_path, config, "--execute") == 0 and len(api.sent) == 2


def test_a_damaged_line_is_reported_even_after_a_long_outage(tmp_path: Path, api: Api) -> None:
    config, outbox = write_config(tmp_path), tmp_path / "alerts.jsonl"
    outbox.write_text('{"check": "ba\n')
    write_outbox(outbox, alert(30 * 60, "disk", "warn"))
    assert drain(tmp_path, config, "--execute") == 0
    assert len(api.sent) == 1 and "alert_outbox" in api.sent[0]["text"]


def test_a_reminder_sent_again_by_the_operator_is_sent(tmp_path: Path, api: Api) -> None:
    config = write_config(tmp_path)
    write_outbox(tmp_path / "alerts.jsonl", {**alert(400, "backup", "crit"), "reminder": True})
    api.replies = [0]
    assert drain(tmp_path, config, "--execute") == 4
    write_outbox(tmp_path / "alerts.jsonl", {**alert(40, "backup", "crit"), "reminder": True})
    api.replies = [429]  # refused for now: the operator's order still stands on the next run
    assert drain(tmp_path, config, "--execute", "--requeue", "all") == 1 and api.sent == []
    assert drain(tmp_path, config, "--execute") == 0 and len(api.sent) == 2


def test_a_ledger_that_cannot_be_written_sends_nothing(
    tmp_path: Path, api: Api, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(tmp_path)
    write_outbox(tmp_path / "alerts.jsonl", alert(9))

    def full(_path: Path, _line: str) -> None:
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(alerting, "append_line", full)
        assert drain(tmp_path, config, "--execute") == 1 and api.paths == []
    assert "cannot be written" in capsys.readouterr().err
    assert drain(tmp_path, config, "--execute") == 0 and len(api.sent) == 1


def test_a_torn_ledger_record_never_stops_later_alerts(tmp_path: Path, api: Api) -> None:
    config, ledger = write_config(tmp_path), tmp_path / "ledger.jsonl"
    write_outbox(tmp_path / "alerts.jsonl", alert(9))
    assert drain(tmp_path, config, "--execute") == 0
    with open(ledger, "a", encoding="utf-8") as handle:
        handle.write('{"at": "2026')
    for n in (2, 3):
        write_outbox(tmp_path / "alerts.jsonl", alert(1, f"check{n}", "crit"))
        assert drain(tmp_path, config, "--execute") == 0 and len(api.sent) == n


@pytest.mark.parametrize("status", [0, 502])
def test_no_clear_answer_is_never_sent_twice_by_itself(
    tmp_path: Path, api: Api, status: int
) -> None:
    config = write_config(tmp_path)
    write_outbox(tmp_path / "alerts.jsonl", alert(9))
    api.replies = [status]
    assert drain(tmp_path, config, "--execute") == 4
    assert drain(tmp_path, config, "--execute") == 4 and api.sent == []
    assert drain(tmp_path, config, "--execute", "--requeue", "all") == 0 and len(api.sent) == 1


def test_the_token_never_reaches_output_or_ledger(
    tmp_path: Path, api: Api, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = write_config(tmp_path)
    write_outbox(tmp_path / "alerts.jsonl", alert(9))
    api.replies = [401, 0]
    drain(tmp_path, config, "--execute")
    drain(tmp_path, config, "--execute")
    monkeypatch.setattr(telegram, "API", ("127.0.0.1", 1))  # nothing listens
    write_outbox(tmp_path / "alerts.jsonl", alert(5))
    drain(tmp_path, config, "--execute")
    captured = capsys.readouterr()
    text = captured.out + captured.err + (tmp_path / "ledger.jsonl").read_text()
    assert "HTTP 401" in text and "connection to the alert channel failed" in text
    assert TOKEN not in text and TOKEN.split(":")[1] not in text


def test_the_certificate_is_verified(
    tmp_path: Path, api: Api, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(alerting, "tls_context", lambda _config: ssl.create_default_context())
    write_outbox(tmp_path / "alerts.jsonl", alert(9))
    assert drain(tmp_path, write_config(tmp_path), "--execute") == 1
    assert "SSLCertVerificationError" in capsys.readouterr().out and api.paths == []


def test_addresses_and_account_numbers_stay_on_the_host(tmp_path: Path, api: Api) -> None:
    event = {**alert(5), "detail": "10.20.30.40 login 52901234 set 20261222T125749Z is 7.1 h old"}
    write_outbox(tmp_path / "alerts.jsonl", event)
    assert drain(tmp_path, write_config(tmp_path), "--execute") == 0
    assert "<address> login <number> set 20261222T125749Z is 7.1 h old" in api.sent[0]["text"]


def test_config_and_token_rules(
    tmp_path: Path, api: Api, capsys: pytest.CaptureFixture[str]
) -> None:
    write_outbox(tmp_path / "alerts.jsonl", alert(5))
    for change in ({"chat_id": "424242"}, {"chat_id": True}, {"extra": 1}, {"max_per_run": 0}):
        assert drain(tmp_path, write_config(tmp_path, **change)) == 2
    assert drain(tmp_path, write_config(tmp_path, token="not-a-token"), "--execute") == 2
    config = write_config(tmp_path)
    (tmp_path / "bot-token").chmod(0o640)
    assert drain(tmp_path, config) == 2
    example = (ROOT / "deploy" / "config" / "alert-telegram.json.example").read_text()
    config.write_text(example)
    assert drain(tmp_path, config, "--execute") == 3 and api.paths == []
    assert "not-a-token" not in capsys.readouterr().err


def test_the_chat_id_is_found_without_showing_names_or_texts(
    tmp_path: Path, api: Api, capsys: pytest.CaptureFixture[str]
) -> None:
    write_config(tmp_path)
    args = ["telegram-chats", "--token-file", str(tmp_path / "bot-token")]
    assert alerting.main(args, now=lambda: NOW) == 0 and "press Start" in capsys.readouterr().out
    api.updates = [
        {"message": {"chat": {"id": CHAT, "type": "private", "first_name": "N"}, "text": "hi"}}
    ]
    assert alerting.main(args, now=lambda: NOW) == 0
    assert capsys.readouterr().out.strip() == f"chat_id {CHAT} (private)"
    api.replies = [401]
    assert alerting.main(args, now=lambda: NOW) == 1
    assert TOKEN not in capsys.readouterr().err

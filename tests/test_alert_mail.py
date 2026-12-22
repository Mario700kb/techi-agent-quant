"""P1-08 (OD-27): the outbox mail drainer delivers each alert once, over verified TLS, and is BLOCKED while the
sender is not configured. The mail server is an in-process fake bound to 127.0.0.1 with a synthetic CA."""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import smtplib
import socket
import ssl
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from deploy.techi_ops import alerting
from tests.markers import posix_only

pytestmark = posix_only  # host tool: POSIX file modes, owners and flock

NOW = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.UTC)
PASSWORD = "synthetic-test-password-not-a-secret-0000"
USER = "techi-alerts"
ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------- synthetic PKI and fake SMTP server
@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    folder = tmp_path_factory.mktemp("pki")
    start, end = NOW - dt.timedelta(days=1), dt.datetime.now(dt.UTC) + dt.timedelta(days=30)
    ca_key, leaf_key = (
        ec.generate_private_key(ec.SECP256R1()),
        ec.generate_private_key(ec.SECP256R1()),
    )
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "techi synthetic test CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(start).not_valid_after(end)
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                       data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                       crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))  # fmt: skip
    import ipaddress

    leaf = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]))
            .issuer_name(ca_name).public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(start).not_valid_after(end)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))  # fmt: skip
    paths = {"ca": folder / "ca.pem", "cert": folder / "cert.pem", "key": folder / "key.pem"}
    paths["ca"].write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    paths["cert"].write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    paths["key"].write_bytes(leaf_key.private_bytes(serialization.Encoding.PEM,
                                                    serialization.PrivateFormat.PKCS8,
                                                    serialization.NoEncryption()))  # fmt: skip
    return paths


class FakeSmtp:
    """A minimal ESMTP server on 127.0.0.1: STARTTLS or implicit TLS, AUTH PLAIN, scripted failures."""

    def __init__(
        self, pki: dict[str, Path], mode: str = "starttls", offer_starttls: bool = True
    ) -> None:
        self.mode, self.offer_starttls = mode, offer_starttls
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(pki["cert"], pki["key"])
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.messages: list[bytes] = []
        self.auth: list[tuple[str, str]] = []
        self.connections = 0
        self.attempts = 0
        self.fail_data: set[int] = set()  # data attempts answered 451 (not delivered)
        self.drop_data: set[int] = set()  # data attempts whose connection drops before the reply
        self.reject_data: set[int] = set()  # data attempts answered 554 (permanent, not delivered)
        self.reject_rcpt: set[int] = set()  # RCPT commands answered 550 (permanent)
        self.rcpts = 0
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.listener.close()
        self.thread.join(5)

    def subjects(self) -> list[str]:
        out = []
        for raw in self.messages:
            for line in raw.decode().split("\r\n"):
                if line.startswith("Subject: "):
                    out.append(line.removeprefix("Subject: "))
        return out

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            self.connections += 1
            try:
                self._handle(conn)
            except (OSError, ssl.SSLError, ValueError):
                pass
            finally:
                conn.close()

    def _handle(self, conn: Any) -> None:
        tls = self.mode == "tls"
        if tls:
            conn = self.context.wrap_socket(conn, server_side=True)
        reader = conn.makefile("rb")

        def send(text: str) -> None:
            conn.sendall(text.encode() + b"\r\n")

        send("220 fake.invalid ESMTP")
        while True:
            line = reader.readline()
            if not line:
                return
            command = line.decode().strip()
            verb = command.split(" ", 1)[0].upper()
            if verb == "EHLO":
                extensions = ["fake.invalid"]
                if not tls and self.offer_starttls:
                    extensions.append("STARTTLS")
                if tls:
                    extensions.append("AUTH PLAIN")
                extensions.append("8BITMIME")
                for item in extensions[:-1]:
                    send(f"250-{item}")
                send(f"250 {extensions[-1]}")
            elif verb == "STARTTLS" and not tls:
                send("220 go ahead")
                conn = self.context.wrap_socket(conn, server_side=True)
                reader, tls = conn.makefile("rb"), True
            elif verb == "AUTH" and tls:
                _, user, secret = base64.b64decode(command.split()[2]).decode().split("\0")
                self.auth.append((user, secret))
                send(
                    "235 ok" if (user, secret) == (USER, PASSWORD) else "535 authentication failed"
                )
            elif verb == "RCPT":
                index, self.rcpts = self.rcpts, self.rcpts + 1
                send("550 mailbox unavailable" if index in self.reject_rcpt else "250 ok")
            elif verb in ("MAIL", "RSET", "NOOP"):
                send("250 ok")
            elif verb == "DATA":
                send("354 end with <CRLF>.<CRLF>")
                data = b""
                while not data.endswith(b"\r\n.\r\n"):
                    chunk = reader.readline()
                    if not chunk:
                        return
                    data += chunk
                index, self.attempts = self.attempts, self.attempts + 1
                if index in self.drop_data:
                    conn.close()
                    return
                if index in self.fail_data:
                    send("451 try again later")
                elif index in self.reject_data:
                    send("554 rejected by the content filter")
                else:
                    self.messages.append(data)
                    send("250 queued")
            elif verb == "QUIT":
                send("221 bye")
                return
            else:
                send("502 not implemented")


@pytest.fixture
def server(pki: dict[str, Path]) -> Iterator[FakeSmtp]:
    fake = FakeSmtp(pki)
    yield fake
    fake.close()


# ---------------------------------------------------------------------- helpers
def write_config(tmp_path: Path, pki: dict[str, Path], port: int, **change: Any) -> Path:
    credential = tmp_path / "smtp-password"
    credential.write_text(PASSWORD + "\n")
    credential.chmod(0o600)
    body: dict[str, Any] = {"format": "techi-alert-mail/1", "smtp_host": "127.0.0.1", "smtp_port": port,
                            "security": "starttls", "from": "alerts@example.org", "to": ["ops@example.org"],
                            "username": USER, "credential_file": str(credential), "ca_file": str(pki["ca"]),
                            "timeout_seconds": 5}  # fmt: skip
    body.update(change)
    body = {k: v for k, v in body.items() if v is not None}
    path = tmp_path / "alert-mail.json"
    path.write_text(json.dumps(body))
    path.chmod(0o644)
    return path


def alert(minutes_ago: int, check: str = "disk", to: str = "warn") -> dict[str, Any]:
    ts = (NOW - dt.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"ts": ts, "check": check, "from": "ok", "to": to, "detail": f"{check} detail"}


def write_outbox(path: Path, *events: dict[str, Any]) -> Path:
    with open(path, "a", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, sort_keys=True) + "\n")
    return path


def drain(tmp_path: Path, config: Path, *extra: str, now: dt.datetime = NOW) -> int:
    args = ["drain", "--config", str(config), "--outbox", str(tmp_path / "alerts.jsonl"),
            "--ledger", str(tmp_path / "ledger.jsonl"), *extra]  # fmt: skip
    return alerting.main(args, now=lambda: now)


def states(tmp_path: Path) -> list[tuple[int, str]]:
    path = tmp_path / "ledger.jsonl"
    if not path.exists():
        return []
    return [(r["line"], r["state"]) for r in map(json.loads, path.read_text().splitlines())]


# ---------------------------------------------------------------------- BLOCKED / refused
def test_absent_config_is_blocked_and_nothing_changes(tmp_path: Path,
                                                      capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    outbox = write_outbox(tmp_path / "alerts.jsonl", alert(5))
    before = outbox.read_bytes()
    assert drain(tmp_path, tmp_path / "absent.json", "--execute") == 3
    assert "BLOCKED" in capsys.readouterr().err
    assert outbox.read_bytes() == before and not (tmp_path / "ledger.jsonl").exists()
    assert drain(tmp_path, tmp_path / "absent.json") == 3  # the dry run too: nothing to render with


def test_the_shipped_example_config_is_not_configured(tmp_path: Path) -> None:
    example = ROOT / "deploy" / "config" / "alert-mail.json.example"
    with pytest.raises(alerting.Blocked, match="placeholders"):
        alerting.parse_config(json.loads(example.read_text()))


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644])
def test_a_group_or_world_readable_credential_file_is_refused(
    tmp_path: Path,
    pki: dict[str, Path],
    server: FakeSmtp,
    mode: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_outbox(tmp_path / "alerts.jsonl", alert(5))
    config = write_config(tmp_path, pki, server.port)
    (tmp_path / "smtp-password").chmod(mode)
    assert drain(tmp_path, config, "--execute") == 2
    assert "chmod 0600" in capsys.readouterr().err
    assert server.connections == 0 and states(tmp_path) == []


def test_a_group_writable_config_and_bad_values_are_refused(
    tmp_path: Path, pki: dict[str, Path]
) -> None:
    config = write_config(tmp_path, pki, 2525)
    config.chmod(0o664)
    with pytest.raises(alerting.Refused, match="writable"):
        alerting.load_config(config)
    config.chmod(0o644)
    for change, match in (({"security": "none"}, "plaintext"), ({"extra": 1}, "unknown"),
                          ({"max_per_run": 500}, "max_per_run"), ({"username": None}, "together"),
                          ({"to": []}, "addresses")):  # fmt: skip
        with pytest.raises(alerting.Refused, match=match):
            alerting.load_config(write_config(tmp_path, pki, 2525, **change))


# ---------------------------------------------------------------------- dry run
def test_dry_run_renders_the_exact_messages_without_any_connection(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    write_outbox(tmp_path / "alerts.jsonl", alert(10), alert(5, "memory", "crit"))
    config = write_config(tmp_path, pki, server.port)

    def no_network(*_a: Any, **_k: Any) -> None:
        raise AssertionError("the dry run opened a connection")

    monkeypatch.setattr(socket, "create_connection", no_network)
    assert drain(tmp_path, config) == 0
    out = capsys.readouterr().out
    assert "Subject: [TECHI] production VM: disk ok -> WARN" in out
    assert "Subject: [TECHI] production VM: memory ok -> CRIT" in out
    assert "To: ops@example.org" in out and '"send": 2' in out and "no connection opened" in out
    assert PASSWORD not in out
    assert server.connections == 0 and not (tmp_path / "ledger.jsonl").exists()


# ---------------------------------------------------------------------- delivery
def test_each_alert_is_delivered_once_across_runs(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp
) -> None:
    outbox = write_outbox(
        tmp_path / "alerts.jsonl", alert(30), alert(20, "memory"), alert(10, "backup", "crit")
    )
    before = outbox.read_bytes()
    config = write_config(tmp_path, pki, server.port)
    assert drain(tmp_path, config, "--execute") == 0
    assert len(server.messages) == 3 and server.auth == [(USER, PASSWORD)]
    assert [s for _, s in states(tmp_path)] == ["sending", "delivered"] * 3
    assert outbox.read_bytes() == before  # the outbox is never changed
    assert oct((tmp_path / "ledger.jsonl").stat().st_mode & 0o777) == "0o600"
    assert drain(tmp_path, config, "--execute") == 0
    assert len(server.messages) == 3  # nothing re-sent
    write_outbox(outbox, alert(1, "containers", "crit"))
    assert drain(tmp_path, config, "--execute") == 0
    assert len(server.messages) == 4 and server.subjects()[-1].endswith("containers ok -> CRIT")
    message = server.messages[0].decode()
    assert "Message-ID: <1-" in message and "X-TECHI-Alert-Id: 1-" in message


def test_implicit_tls_works(tmp_path: Path, pki: dict[str, Path]) -> None:
    fake = FakeSmtp(pki, mode="tls")
    try:
        write_outbox(tmp_path / "alerts.jsonl", alert(5))
        assert (
            drain(tmp_path, write_config(tmp_path, pki, fake.port, security="tls"), "--execute")
            == 0
        )
        assert len(fake.messages) == 1
    finally:
        fake.close()


def test_a_refused_message_is_retried_and_earlier_ones_are_not(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp
) -> None:
    write_outbox(tmp_path / "alerts.jsonl", alert(30, "a"), alert(20, "b"), alert(10, "c"))
    config = write_config(tmp_path, pki, server.port)
    server.fail_data = {1}
    assert drain(tmp_path, config, "--execute") == 1  # b refused for now: c does not wait for it
    assert [s.split(": ")[1].split()[0] for s in server.subjects()] == ["a", "c"]
    assert (2, "failed") in states(tmp_path)
    assert drain(tmp_path, config, "--execute") == 0
    assert [s.split(": ")[1].split()[0] for s in server.subjects()] == ["a", "c", "b"]


def test_invalid_unicode_never_stops_the_queue(tmp_path: Path, pki: dict[str, Path], server: FakeSmtp) -> None:
    write_outbox(tmp_path / "alerts.jsonl", {**alert(9, "a"), "detail": "torn \ud800"}, alert(5, "b"))
    assert drain(tmp_path, write_config(tmp_path, pki, server.port), "--execute") == 0
    assert checks(server) == ["a", "b"]


def checks(server: FakeSmtp) -> list[str]:
    return [s.split(": ")[1].split()[0] for s in server.subjects()]


def test_a_permanent_rejection_is_recorded_and_never_blocks_newer_alerts(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp, capsys: pytest.CaptureFixture[str]
) -> None:
    write_outbox(
        tmp_path / "alerts.jsonl", alert(40, "a"), alert(30, "b"), alert(20, "c"), alert(10, "d")
    )
    config = write_config(tmp_path, pki, server.port)
    server.reject_data, server.reject_rcpt = {1}, {2}  # b: 554 after DATA; c: 550 at RCPT
    assert drain(tmp_path, config, "--execute") == 1  # visible, but the run went on
    assert checks(server) == ["a", "d"]
    final = dict(states(tmp_path))
    assert final == {1: "delivered", 2: "rejected", 3: "rejected", 4: "delivered"}
    ledger = (tmp_path / "ledger.jsonl").read_text()
    assert '"error": "DATA 554"' in ledger and '"error": "RCPT 550"' in ledger
    assert "content filter" not in ledger + capsys.readouterr().out  # the SMTP code only
    assert drain(tmp_path, config, "--execute") == 0  # rejected alerts are never retried
    assert checks(server) == ["a", "d"]


def test_three_consecutive_rejections_stop_the_run(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp
) -> None:
    write_outbox(tmp_path / "alerts.jsonl", *(alert(50 - i, f"c{i}") for i in range(4)))
    config = write_config(tmp_path, pki, server.port)
    server.reject_data = {0, 1, 2}
    assert drain(tmp_path, config, "--execute") == 1
    assert server.messages == [] and states(tmp_path)[-1] == (3, "rejected")
    assert drain(tmp_path, config, "--execute") == 0  # likely a configuration problem: c3 waited
    assert checks(server) == ["c3"]


def test_a_connection_lost_in_the_data_phase_is_ambiguous_until_the_operator_decides(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp, capsys: pytest.CaptureFixture[str]
) -> None:
    write_outbox(tmp_path / "alerts.jsonl", alert(20, "a"), alert(10, "b"))
    config = write_config(tmp_path, pki, server.port)
    server.drop_data = {0}
    assert drain(tmp_path, config, "--execute") == alerting.EXIT_AMBIGUOUS
    assert states(tmp_path) == [(1, "sending"), (1, "uncertain")]
    first_id = alerting.read_outbox(tmp_path / "alerts.jsonl")[0].id
    assert drain(tmp_path, config, "--execute") == 4  # b is sent, a (maybe delivered) is not
    assert checks(server) == ["b"]
    out = capsys.readouterr().out
    assert (
        f"1 AMBIGUOUS alert(s) (delivery unknown, never retried automatically): {first_id}" in out
    )
    assert '"ambiguous": 1' in out
    assert drain(tmp_path, config) == 4  # the dry run says so too
    assert (
        drain(tmp_path, config, "--execute", "--requeue", "9-0000") == 2
    )  # not an ambiguous alert
    assert drain(tmp_path, config, "--requeue", first_id) == 4  # dry run: nothing written
    assert states(tmp_path)[-1] != (1, "requeued")
    assert (
        drain(tmp_path, config, "--execute", "--requeue", first_id) == 0
    )  # the operator's decision
    assert checks(server) == ["b", "a"]
    assert [s for line, s in states(tmp_path) if line == 1][-3:] == [
        "requeued",
        "sending",
        "delivered",
    ]


def test_a_crash_after_sending_is_ambiguous_and_can_be_acknowledged(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp
) -> None:
    outbox = write_outbox(tmp_path / "alerts.jsonl", alert(5))
    first = alerting.read_outbox(outbox)[0]
    alerting.Ledger(tmp_path / "ledger.jsonl").append(
        first, "sending", NOW
    )  # killed before the reply
    config = write_config(tmp_path, pki, server.port)
    assert drain(tmp_path, config, "--execute") == 4
    assert server.messages == []
    assert drain(tmp_path, config, "--execute", "--acknowledge", "all") == 0  # it arrived
    assert states(tmp_path)[-1] == (1, "acknowledged")
    assert drain(tmp_path, config, "--execute") == 0 and server.messages == []  # never sent again


def test_rate_limits_per_run_and_per_hour(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp
) -> None:
    write_outbox(tmp_path / "alerts.jsonl", *(alert(50 - i, f"c{i}") for i in range(5)))
    config = write_config(tmp_path, pki, server.port, max_per_run=2, max_per_hour=3)
    assert drain(tmp_path, config, "--execute") == 0
    assert len(server.messages) == 2
    assert drain(tmp_path, config, "--execute") == 0
    assert len(server.messages) == 3  # the hourly limit leaves one
    assert drain(tmp_path, config, "--execute") == 0
    assert len(server.messages) == 3


def test_old_lines_expire_and_a_damaged_line_is_reported_once(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp
) -> None:
    outbox = write_outbox(tmp_path / "alerts.jsonl", alert(60 * 48, "old"), alert(5, "new"))
    with open(outbox, "a", encoding="utf-8") as handle:
        handle.write("not json\nnot json either\n")
        handle.write(json.dumps(alert(1, "torn")))  # no newline yet: still being written
    assert drain(tmp_path, write_config(tmp_path, pki, server.port), "--execute") == 0
    assert [s.split(": ")[1].split()[0] for s in server.subjects()] == ["new", "alert_outbox"]
    assert {(1, "expired"), (3, "invalid"), (2, "delivered"), (4, "delivered")} <= set(states(tmp_path))
    assert all(line != 5 for line, _ in states(tmp_path))


def test_a_rewritten_outbox_is_refused_so_nothing_is_resent(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp
) -> None:
    outbox = write_outbox(tmp_path / "alerts.jsonl", alert(10, "a"), alert(5, "b"))
    config = write_config(tmp_path, pki, server.port)
    assert drain(tmp_path, config, "--execute") == 0
    outbox.write_text(json.dumps(alert(1, "x")) + "\n")  # truncated and replaced
    assert drain(tmp_path, config, "--execute") == 2
    assert len(server.messages) == 2


# ---------------------------------------------------------------------- transport security and secrets
def test_certificate_verification_is_on(tmp_path: Path, pki: dict[str, Path], server: FakeSmtp,
                                        capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    write_outbox(tmp_path / "alerts.jsonl", alert(5))
    config = write_config(
        tmp_path, pki, server.port, ca_file=None
    )  # the synthetic CA is not trusted
    assert drain(tmp_path, config, "--execute") == 1
    out = capsys.readouterr().out
    assert "SSLCertVerificationError" in out and "stay pending" in out
    assert server.auth == [] and server.messages == [] and states(tmp_path) == []


def test_the_host_name_is_verified(tmp_path: Path, pki: dict[str, Path], server: FakeSmtp,
                                   capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    write_outbox(tmp_path / "alerts.jsonl", alert(5))
    config = write_config(
        tmp_path, pki, server.port, smtp_host="localhost"
    )  # cert is for 127.0.0.1 only
    assert drain(tmp_path, config, "--execute") == 1
    out = capsys.readouterr().out
    assert "SSLCertVerificationError" in out and "mismatch" in out.lower()
    assert server.auth == [] and server.messages == []


def test_a_context_without_host_name_checks_is_refused(
    tmp_path: Path, pki: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real = ssl.create_default_context

    def lax(*args: Any, **kwargs: Any) -> ssl.SSLContext:
        context = real(*args, **kwargs)
        context.check_hostname = False
        return context

    monkeypatch.setattr(ssl, "create_default_context", lax)
    config = alerting.load_config(write_config(tmp_path, pki, 2525))
    with pytest.raises(alerting.Refused, match="host-name verification"):
        alerting.tls_context(config)


def test_a_second_concurrent_drain_is_refused(tmp_path: Path, pki: dict[str, Path], server: FakeSmtp,
                                             capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    import fcntl

    write_outbox(tmp_path / "alerts.jsonl", alert(5))
    config = write_config(tmp_path, pki, server.port)
    lock = os.open(tmp_path / "ledger.jsonl.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)  # another drain holds it
        assert drain(tmp_path, config, "--execute") == 1
        assert "another techi-alert drain is running" in capsys.readouterr().err
        assert server.connections == 0 and states(tmp_path) == []
    finally:
        os.close(lock)
    assert drain(tmp_path, config, "--execute") == 0 and len(server.messages) == 1


def test_the_credential_file_is_read_without_following_a_symlink(
    tmp_path: Path, pki: dict[str, Path]
) -> None:
    config = alerting.load_config(write_config(tmp_path, pki, 2525))
    assert alerting.read_password(config) == PASSWORD
    target = tmp_path / "smtp-password"
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(alerting.Refused, match="symlink"):
        alerting.read_password(alerting.MailConfig(**{**config.__dict__, "credential_file": link}))
    target.chmod(0o640)  # changed after load_config: the open descriptor is checked again
    with pytest.raises(alerting.Refused, match="chmod 0600"):
        alerting.read_password(config)


NON_ASCII = "synthetic-p\u00e4ssw\u00f6rd-\u00fc-not-a-secret"


def test_a_non_ascii_password_is_refused_without_echoing_it(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp, capsys: pytest.CaptureFixture[str]
) -> None:
    write_outbox(tmp_path / "alerts.jsonl", alert(5))
    config = write_config(tmp_path, pki, server.port)
    (tmp_path / "smtp-password").write_text(NON_ASCII + "\n", encoding="utf-8")
    assert drain(tmp_path, config, "--execute") == 2
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "must be ASCII" in text
    assert not any(ch in text for ch in "\u00e4\u00f6\u00fc") and "synthetic-p" not in text
    assert server.connections == 0


def test_any_exception_in_the_session_reports_only_its_class(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    write_outbox(tmp_path / "alerts.jsonl", alert(5))
    config = write_config(tmp_path, pki, server.port)
    monkeypatch.setattr(
        alerting, "read_password", lambda _config: NON_ASCII
    )  # smtplib: UnicodeEncodeError
    assert drain(tmp_path, config, "--execute") == 1
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "connection to the alert channel failed: UnicodeEncodeError;" in text
    assert "Traceback" not in text and not any(ch in text for ch in "\u00e4\u00f6\u00fc")
    assert "synthetic-p" not in text and states(tmp_path) == []


def test_starttls_is_required_never_a_plaintext_fallback(
    tmp_path: Path, pki: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeSmtp(pki, offer_starttls=False)
    try:
        write_outbox(tmp_path / "alerts.jsonl", alert(5))
        assert drain(tmp_path, write_config(tmp_path, pki, fake.port), "--execute") == 1
        assert "STARTTLS" in capsys.readouterr().out
        assert fake.auth == [] and fake.messages == []
    finally:
        fake.close()


def test_no_secret_reaches_output_errors_or_the_ledger(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp, capsys: pytest.CaptureFixture[str]
) -> None:
    write_outbox(tmp_path / "alerts.jsonl", alert(5))
    config = write_config(tmp_path, pki, server.port)
    (tmp_path / "smtp-password").write_text("wrong-" + PASSWORD + "\n")
    assert drain(tmp_path, config, "--execute") == 1  # authentication refused
    captured = capsys.readouterr()
    assert "SMTPAuthenticationError 535" in captured.out
    (tmp_path / "smtp-password").write_text(PASSWORD + "\n")
    assert drain(tmp_path, config) == 0 and drain(tmp_path, config, "--execute") == 0
    captured2 = capsys.readouterr()
    text = captured.out + captured.err + captured2.out + captured2.err
    assert PASSWORD not in text and PASSWORD not in (tmp_path / "ledger.jsonl").read_text()
    assert all(PASSWORD.encode() not in m for m in server.messages)


# ---------------------------------------------------------------------- test alert and heartbeat
def test_the_test_alert_goes_through_the_normal_path(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp
) -> None:
    outbox = tmp_path / "alerts.jsonl"
    absent = ["--config", str(tmp_path / "absent.json"), "--outbox", str(outbox)]
    assert (
        alerting.main(["test-alert", *absent, "--execute"], now=lambda: NOW) == 3
    )  # no sender yet
    assert not outbox.exists()  # nothing reaches the outbox before a sender exists
    config = write_config(tmp_path, pki, server.port)
    args = ["test-alert", "--config", str(config), "--outbox", str(outbox)]
    assert alerting.main(args, now=lambda: NOW) == 0
    assert not outbox.exists()  # dry run
    assert alerting.main([*args, "--execute"], now=lambda: NOW) == 0
    assert oct(outbox.stat().st_mode & 0o777) == "0o600"
    assert drain(tmp_path, config, "--execute") == 0
    assert server.subjects() == ["[TECHI] production VM: test_alert ok -> OK (TEST)"]


def _report(path: Path, minutes_ago: float, status: str = "warn") -> Path:
    generated = (NOW - dt.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(
        json.dumps({"version": 1, "generated_at": generated, "status": status, "checks": []})
    )
    return path


@pytest.mark.parametrize(
    ("minutes", "code", "word"), [(4, 0, "ok"), (16, 2, "stale"), (-30, 2, "stale")]
)
def test_heartbeat_reads_the_report_age(
    tmp_path: Path, minutes: float, code: int, word: str
) -> None:
    status, info = alerting.heartbeat(_report(tmp_path / "health.json", minutes), 15, NOW)
    assert (status, info["heartbeat"]) == (code, word) and info["overall"] == "warn"


def test_heartbeat_missing_report_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert alerting.heartbeat(tmp_path / "absent.json", 15, NOW)[0] == 2
    (tmp_path / "bad.json").write_text("{")
    assert alerting.heartbeat(tmp_path / "bad.json", 15, NOW)[1]["heartbeat"] == "missing"
    report = _report(tmp_path / "health.json", 3, "crit")
    assert alerting.main(["heartbeat", "--report", str(report)], now=lambda: NOW) == 0
    assert capsys.readouterr().out.strip() == "HEARTBEAT OK age=180s overall=crit"


def test_the_monitor_itself_never_sends_mail() -> None:
    from deploy.techi_ops import monitor

    with pytest.raises(alerting.Blocked, match="techi-alert drain"):
        monitor.notifier("email")
    assert "smtplib" not in (ROOT / "deploy" / "techi_ops" / "monitor.py").read_text()


@pytest.mark.parametrize("channel", ["mail", "telegram"])
def test_units_are_templates_and_never_enabled_by_the_repository(channel: str) -> None:
    service = (ROOT / "deploy" / "systemd" / f"techi-alert-{channel}.service").read_text()
    timer = (ROOT / "deploy" / "systemd" / f"techi-alert-{channel}.timer").read_text()
    assert service.startswith("# TEMPLATE") and timer.startswith("# TEMPLATE")
    assert "NOT ENABLED" in service and "NOT ENABLED" in timer
    assert f"drain --execute --config /etc/techi/alert-{channel}.json" in service
    assert f"alert-{channel}-ledger.jsonl" in service
    assert "Environment=" not in service  # no secret or setting from the environment
    for directive in ("NoNewPrivileges=yes", "CapabilityBoundingSet=\n", "ProtectSystem=strict",
                      "ReadWritePaths=/var/lib/techi-ops\n", "ProtectHome=yes", "PrivateTmp=yes",
                      "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX", "LockPersonality=yes",
                      "MemoryDenyWriteExecute=yes", "RestrictNamespaces=yes", "ProtectKernelLogs=yes",
                      "SystemCallFilter=@system-service"):  # fmt: skip
        assert directive in service, directive
    assert service.count("ReadWritePaths=") == 1  # only the outbox / ledger directory
    assert os.access(ROOT / "deploy" / "bin" / "techi-alert", os.X_OK)


def test_messages_the_server_keeps_refusing_never_block_a_new_alert(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp
) -> None:
    write_outbox(tmp_path / "alerts.jsonl", alert(30, "a"), alert(29, "b"), alert(28, "c"))
    config = write_config(tmp_path, pki, server.port)
    server.fail_data = {0, 1, 2, 4, 5, 6}
    assert drain(tmp_path, config, "--execute") == 1 and server.attempts == 3  # stops after three refusals
    write_outbox(tmp_path / "alerts.jsonl", alert(5, "backup"))
    assert drain(tmp_path, config, "--execute") == 1
    assert checks(server) == ["backup"]


def test_invalid_unicode_in_a_report_or_a_name_never_stops_the_queue(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp
) -> None:
    write_outbox(tmp_path / "alerts.jsonl", {**alert(9, "a"), "report": [["text", "torn \ud800 \u2028 x"]]},
                 {**alert(8, "b"), "check": "b\u2028c"}, alert(5, "d"))  # fmt: skip
    assert drain(tmp_path, write_config(tmp_path, pki, server.port), "--execute") == 0
    assert len(server.messages) == 3


def test_refused_alerts_take_turns_and_none_starves(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, tried = alerting._send, []

    def fake(smtp, config, message, before):  # a, b, c are refused for ever, d only the first time
        name = message["Subject"].split(": ")[1].split(" ")[0]
        tried.append(name)
        return ("failed", "DATA 451") if name in "abc" or tried.count("d") == 1 else real(smtp, config, message, before)

    monkeypatch.setattr(alerting, "_send", fake)
    outbox, config = tmp_path / "alerts.jsonl", write_config(tmp_path, pki, server.port)
    write_outbox(outbox, alert(30, "a"), alert(29, "b"), alert(28, "c"))
    drain(tmp_path, config, "--execute")
    write_outbox(outbox, alert(5, "d", "crit"))
    for minute in range(1, 5):
        drain(tmp_path, config, "--execute", now=NOW + dt.timedelta(minutes=minute))
    assert checks(server) == ["d"]


def test_a_server_that_hangs_up_after_a_refusal_does_not_block_the_next_alert(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, bad = smtplib.SMTP.rcpt, [True]

    def rcpt(self, recipient, options=()):
        if not bad[0]:
            return real(self, recipient)
        self.close()
        return 421, b"bye"

    render = alerting.render
    monkeypatch.setattr(alerting, "render", lambda a, c, now: (bad.__setitem__(0, a.event["check"] == "bad"), render(a, c, now))[1])
    monkeypatch.setattr(smtplib.SMTP, "rcpt", rcpt)
    write_outbox(tmp_path / "alerts.jsonl", alert(30, "bad", "crit"), alert(5, "backup", "crit"))
    config = write_config(tmp_path, pki, server.port)
    for _ in range(3):
        drain(tmp_path, config, "--execute")
    assert checks(server) == ["backup"]


def test_a_test_alert_that_cannot_be_written_says_so(
    tmp_path: Path, pki: dict[str, Path], server: FakeSmtp, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(tmp_path, pki, server.port)
    assert alerting.main(["test-alert", "--config", str(config), "--outbox", str(tmp_path), "--execute"], now=lambda: NOW) == 1
    assert "was not written" in capsys.readouterr().err

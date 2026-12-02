"""The terminal gateway certificates must pass Python's strict X.509 verification (production 2026-12-02)."""

from __future__ import annotations

import shutil
import socket
import ssl
import subprocess
import threading
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "deploy" / "host" / "techi-terminal-tls"

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")


def handshake(directory: Path, name: str) -> str:
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(directory / "tls.pem", directory / "tls.key")
    listener = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        conn, _ = listener.accept()
        try:
            server.wrap_socket(conn, server_side=True).close()
        except (ssl.SSLError, OSError):
            conn.close()

    threading.Thread(target=serve, daemon=True).start()
    client = ssl.create_default_context(cafile=str(directory / "ca.pem"))
    client.verify_flags |= ssl.VERIFY_X509_STRICT  # the default from Python 3.13 on
    port = listener.getsockname()[1]
    with client.wrap_socket(
        socket.create_connection(("127.0.0.1", port)), server_hostname=name
    ) as tls:
        return str(tls.version())


def test_issued_certificates_pass_a_strict_handshake(tmp_path: Path) -> None:
    subprocess.run(["sh", str(SCRIPT), "mt5-ea", "172.31.253.10", str(tmp_path)], check=True,
                   capture_output=True)  # fmt: skip
    assert handshake(tmp_path, "mt5-ea").startswith("TLS")
    text = subprocess.run(["openssl", "x509", "-in", str(tmp_path / "ca.pem"), "-noout", "-text"],
                          check=True, capture_output=True, text=True).stdout  # fmt: skip
    assert "Certificate Sign, CRL Sign" in text and "pathlen:0" in text
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "ca.pem",
        "tls.key",
        "tls.pem",
    ]  # no CA key left


def test_bad_arguments_are_refused(tmp_path: Path) -> None:
    for args in (["MT5;rm", "172.31.253.10"], ["mt5-ea", "not-an-ip"], ["mt5-ea"]):
        result = subprocess.run(
            ["sh", str(SCRIPT), *args, str(tmp_path)], capture_output=True, check=False
        )
        assert result.returncode == 2

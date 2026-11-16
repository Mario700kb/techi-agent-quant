"""R5-B9 rehearsal client. Runs INSIDE the techi-api image (python + maq_api.security.totp),
on the client network, against the NPM emulator. Prints one JSON object; the shell harness
(tools/ci/edge-rehearsal.sh) asserts on it. Synthetic credentials only.

    python /edge/edge_client.py spoof   USER PASSWORD SPOOF_IP     # login from a non-admin peer
    python /edge/edge_client.py direct  USER PASSWORD SPOOF_IP API_URL   # untrusted peer on ingress
    python /edge/edge_client.py enrol   USER PASSWORD              # admin peer: enrol + SSE + limits
    python /edge/edge_client.py isolation HOST:PORT ...            # every target must be unreachable
    python /edge/edge_client.py realip  USER PASSWORD X_REAL_IP REQUEST_ID   # via :8443 (real_ip)
"""

from __future__ import annotations

import base64
import http.client
import json
import socket
import ssl
import sys
import time
from http.cookies import SimpleCookie
from typing import Any

DOMAIN = "techi.test"
ORIGIN = f"https://{DOMAIN}"
CONTEXT = ssl.create_default_context()
CONTEXT.check_hostname = False
CONTEXT.verify_mode = ssl.CERT_NONE  # the emulator's throw-away internal CA (TLS itself is NPM's)


class Client:
    def __init__(self, host: str = DOMAIN, tls: bool = True, port: int | None = None) -> None:
        self.host, self.tls, self.port = host, tls, port
        self.cookies: dict[str, str] = {}
        self.csrf: str | None = None

    def conn(self, timeout: float = 15) -> http.client.HTTPConnection:
        if self.tls:
            return http.client.HTTPSConnection(self.host, self.port or 443, timeout=timeout,
                                               context=CONTEXT)  # fmt: skip
        return http.client.HTTPConnection(self.host, self.port or 80, timeout=timeout)

    def request(self, method: str, path: str, body: Any = None,
                headers: dict[str, str] | None = None, raw: bytes | None = None) -> tuple[int, dict[str, str], bytes]:  # fmt: skip
        conn = self.conn()
        all_headers = {"Host": DOMAIN, "Origin": ORIGIN, **(headers or {})}
        if self.cookies:
            all_headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if self.csrf:
            all_headers["X-CSRF-Token"] = self.csrf
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            all_headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=all_headers)
        response = conn.getresponse()
        payload = response.read()
        for name, value in response.getheaders():
            if name.lower() == "set-cookie":
                for key, morsel in SimpleCookie(value).items():
                    self.cookies[key] = morsel.value
        conn.close()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, payload


def login(client: Client, user: str, password: str, extra: dict[str, str]) -> tuple[int, Any]:
    status, _, payload = client.request("POST", "/api/v1/auth/login",
                                        {"username": user, "password": password}, extra)  # fmt: skip
    try:
        return status, json.loads(payload)
    except ValueError:
        return status, payload.decode(errors="replace")[:200]


def spoof(user: str, password: str, spoof_ip: str) -> dict[str, Any]:
    headers = {"X-Forwarded-For": spoof_ip, "X-Real-IP": spoof_ip,
               "X-Request-ID": "edge-spoof-0001"}  # fmt: skip
    status, body = login(Client(), user, password, headers)
    return {"status": status, "body": body}


def direct(user: str, password: str, spoof_ip: str, api: str) -> dict[str, Any]:
    host, _, port = api.partition(":")
    client = Client(host=host, tls=False, port=int(port))
    headers = {"X-Forwarded-For": spoof_ip, "X-Forwarded-Proto": "https",
               "X-Request-ID": "edge-direct-0001"}  # fmt: skip
    status, body = login(client, user, password, headers)
    return {"status": status, "body": body}


def realip(user: str, password: str, real_ip: str, request_id: str) -> dict[str, Any]:
    """Through the :8443 listener, which trusts X-Real-IP from private peers like NPM."""
    headers = {"X-Real-IP": real_ip, "X-Request-ID": request_id}
    status, body = login(Client(port=8443), user, password, headers)
    return {"status": status, "body": body}


def b32decode(value: str) -> bytes:
    return base64.b32decode(value + "=" * (-len(value) % 8))


def sse_ticks(client: Client, count: int = 3) -> list[float]:
    conn = client.conn(timeout=10)
    headers = {"Host": DOMAIN, "Cookie": "; ".join(f"{k}={v}" for k, v in client.cookies.items()),
               "Accept": "text/event-stream"}  # fmt: skip
    start = time.monotonic()
    conn.request("GET", "/api/v1/stream?interval=0.5", headers=headers)
    response = conn.getresponse()
    if response.status != 200:
        return [-float(response.status)]
    arrivals: list[float] = []
    while len(arrivals) < count:
        line = response.fp.readline()
        if not line:
            break
        if line.startswith(b"event: tick"):
            arrivals.append(round(time.monotonic() - start, 2))
    conn.close()
    return arrivals


def enrol(user: str, password: str) -> dict[str, Any]:
    from maq_api.security import totp

    out: dict[str, Any] = {}
    client = Client()
    status, headers, _ = client.request("GET", "/api/v1/livez",
                                        headers={"X-Request-ID": "edge-livez-0001"})  # fmt: skip
    out["livez"] = status
    out["hsts"] = headers.get("strict-transport-security")
    out["request_id_header"] = bool(headers.get("x-request-id"))
    status, body = login(client, user, password, {"X-Forwarded-For": "203.0.113.9",
                                                  "X-Request-ID": "edge-admin-0001"})  # fmt: skip
    out["login"] = status
    if status != 200 or not isinstance(body, dict):
        out["login_body"] = body
        return out
    client.csrf = body["csrf_token"]
    status, _, payload = client.request("POST", "/api/v1/auth/totp/enrol")
    out["enrol"] = status
    secret = b32decode(json.loads(payload)["secret"])
    code = totp.code_at(secret, totp.current_step())
    status, _, payload = client.request("POST", "/api/v1/auth/totp/enrol/confirm", {"code": code})
    out["confirm"] = status
    client.csrf = json.loads(payload).get("csrf_token", client.csrf)
    status, _, _ = client.request("GET", "/api/v1/auth/session")
    out["session"] = status
    out["sse_arrivals"] = sse_ticks(client)
    try:  # the edge may answer 413 or reset the connection while the body is still uploading
        status, _, _ = client.request("POST", "/api/v1/auth/login", raw=b"x" * (2 * 1024 * 1024),
                                      headers={"Content-Type": "application/json"})  # fmt: skip
        out["oversized_body"] = status
    except (ConnectionResetError, BrokenPipeError, ssl.SSLError) as error:
        out["oversized_body"] = f"reset ({type(error).__name__})"
    out["unknown_host"] = _unknown_host()
    return out


def _unknown_host() -> str:
    # SNI techi.test (valid certificate) but Host: evil.test -> the catch-all site aborts.
    try:
        conn = http.client.HTTPSConnection(DOMAIN, 443, timeout=5, context=CONTEXT)
        conn.request("GET", "/api/v1/livez", headers={"Host": "evil.test"})
        return f"answered {conn.getresponse().status}"
    except (OSError, http.client.HTTPException) as error:
        return f"refused ({type(error).__name__})"


def isolation(targets: list[str]) -> dict[str, Any]:
    results = {}
    for target in targets:
        host, _, port = target.rpartition(":")
        try:
            with socket.create_connection((host, int(port)), timeout=3):
                results[target] = "REACHABLE"
        except OSError as error:
            results[target] = f"unreachable ({type(error).__name__})"
    return results


def main(argv: list[str]) -> int:
    mode, args = argv[0], argv[1:]
    result = {"spoof": lambda: spoof(*args), "direct": lambda: direct(*args),
              "realip": lambda: realip(*args),
              "enrol": lambda: enrol(*args), "isolation": lambda: isolation(args)}[mode]()  # fmt: skip
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

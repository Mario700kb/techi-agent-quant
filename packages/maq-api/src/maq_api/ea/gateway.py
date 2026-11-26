"""The api's client for the gateway's EA routes (v03.5.0).

Writes (``POST /admin/ea/manifest|command|context``) use the ADMIN token, reads (``GET /ea/status``,
``GET /ea/ledger/{portfolio}``) the read token, like ``services.mt5_accounts.GatewayAdmin``. The api
sends unsigned bodies: the HMAC key stays in the mt5 container. Tokens never appear in an answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

WRITE_TIMEOUT_SECONDS = 15.0
READ_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class GatewayAnswer:
    status: int  # HTTP status; 0 = not reachable / not configured
    body: dict[str, Any]

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class EaGateway:
    def __init__(self, *, url: str | None, admin_token: str | None, read_token: str | None,
                 verify: bool | str = True, transport: httpx.BaseTransport | None = None) -> None:  # fmt: skip
        self._url = (url or "").rstrip("/")
        self._admin, self._read = admin_token, read_token
        self._verify, self._transport = verify, transport

    def __repr__(self) -> str:  # never the tokens
        return f"EaGateway(url={self._url!r}, writes={self.writable}, reads={self.readable})"

    @property
    def writable(self) -> bool:
        return bool(self._url and self._admin)

    @property
    def readable(self) -> bool:
        return bool(self._url and self._read)

    def _call(self, method: str, path: str, token: str | None, timeout: float,
              **kwargs: Any) -> GatewayAnswer:  # fmt: skip
        if not self._url or not token:
            return GatewayAnswer(0, {"error": "gateway_not_configured"})
        try:
            with httpx.Client(base_url=self._url, timeout=timeout, verify=self._verify,
                              transport=self._transport) as client:  # fmt: skip
                response = client.request(method, path, headers={"Authorization": f"Bearer {token}"},
                                          **kwargs)  # fmt: skip
        except httpx.HTTPError as error:
            return GatewayAnswer(
                0, {"error": "gateway_unreachable", "detail": type(error).__name__}
            )
        try:
            body = response.json()
        except ValueError:
            body = {}
        return GatewayAnswer(response.status_code, body if isinstance(body, dict) else {})

    def deliver(self, kind: str, body: dict[str, Any]) -> GatewayAnswer:
        """Send one unsigned body (kind: manifest | command | context)."""
        if kind not in ("manifest", "command", "context"):
            raise ValueError(kind)
        return self._call(
            "POST", f"/admin/ea/{kind}", self._admin, WRITE_TIMEOUT_SECONDS, json=body
        )

    def status(self) -> GatewayAnswer:
        return self._call("GET", "/ea/status", self._read, READ_TIMEOUT_SECONDS)

    def ledger(self, portfolio_id: str, after_seq: int) -> GatewayAnswer:
        return self._call("GET", f"/ea/ledger/{portfolio_id}", self._read, READ_TIMEOUT_SECONDS,
                          params={"after_seq": after_seq})  # fmt: skip

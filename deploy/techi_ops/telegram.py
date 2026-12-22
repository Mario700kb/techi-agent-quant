"""Telegram transport of ``techi-alert`` (AQ #14): the Bot API over verified TLS, standard library only.

One-way: it sends plain text to ONE chat. It never reads or obeys a message; ``chats`` lists chat ids once, at
set-up. The bot token is part of the request path, so no path, URL, reply text or exception text ever leaves
this module: callers get a state and an HTTP code or an exception class.
"""

from __future__ import annotations

import http.client
import json
import re
import ssl
from collections.abc import Callable
from typing import Any, Final

from deploy.techi_ops.common import OpsError, Refused

API: tuple[str, int] = ("api.telegram.org", 443)
TOKEN: Final = re.compile(r"^[0-9]{6,20}:[A-Za-z0-9_-]{30,100}$")
MAX_REPLY: Final = 1 << 20


class Session:
    def __init__(self, token: str, timeout: int, context: ssl.SSLContext) -> None:
        if not TOKEN.fullmatch(token):
            raise Refused("the credential file does not hold a Telegram bot token")
        self._base = f"/bot{token}/"
        # http.client: no proxy from the environment and no redirect is ever followed
        self._http = http.client.HTTPSConnection(*API, timeout=timeout, context=context)
        self._http.connect()

    def _call(self, method: str, body: dict[str, Any]) -> tuple[int, Any]:
        self._http.request("POST", self._base + method, json.dumps(body).encode(),
                           {"Content-Type": "application/json"})  # fmt: skip
        reply = self._http.getresponse()
        raw = reply.read(MAX_REPLY + 1)
        try:
            return reply.status, json.loads(raw)
        except ValueError:
            return reply.status, None

    def send(self, chat_id: int, text: str, before: Callable[[], None], html: bool = False,
             short: str | None = None) -> tuple[str, str]:  # fmt: skip
        """(state, detail): ``delivered``; ``failed`` = Telegram refused it (4xx, 429 included: token, chat or
        rate, so the alert stays pending); ``uncertain`` = no clear answer, it may have arrived. After a 400 or 413,
        which can mean this text, ``short`` is sent once in its place."""
        message = {"chat_id": chat_id, "text": text, "link_preview_options": {"is_disabled": True}}
        note = ""
        before()
        try:
            status, body = self._call("sendMessage", {**message, **({"parse_mode": "HTML"} if html else {})})
            if status in (400, 413) and short is not None:
                note = f"HTTP {status}: short form sent"
                status, body = self._call("sendMessage", {**message, "text": short})
        except Exception as error:
            return "uncertain", type(error).__name__
        if status == 200 and isinstance(body, dict) and body.get("ok") is True:
            return "delivered", note
        return ("failed" if 300 <= status < 500 else "uncertain"), f"HTTP {status}"

    def chats(self) -> list[tuple[int, str]]:
        """(id, type) of the chats that wrote to the bot in the last 24 hours; no name and no text."""
        status, body = self._call("getUpdates", {"timeout": 0, "allowed_updates": ["message"]})
        if status != 200 or not isinstance(body, dict) or body.get("ok") is not True:
            raise OpsError(f"Telegram refused the request (HTTP {status}); check the bot token")
        found: dict[int, str] = {}
        for update in body.get("result") or []:
            chat = (update.get("message") or {}).get("chat") or {}
            if isinstance(chat.get("id"), int):
                found[chat["id"]] = str(chat.get("type"))[:20]
        return sorted(found.items())

    def close(self) -> None:
        self._http.close()

"""The EA context transport for the analysis scheduler (v03.5.0; protocol §8).

Implements the scheduler's ``ContextSender`` protocol (branch techi/v0350-scheduler,
``maq_api.scheduling.context``): ``configured`` and ``async send_context(body)``. The body is
validated unchanged (``ea.compile.context_body``) and sent to the gateway, which numbers it per symbol
and signs it. A context is sent only while an active HYBRID EA assignment exists for its symbol;
otherwise nothing leaves the api. Integration: ``AppContext.context_sender = EaContextSender(...)``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from maq_api.db.session import Database
from maq_api.ea import service
from maq_api.ea.gateway import EaGateway


@dataclass(frozen=True)
class ContextDelivery:
    """Field-compatible with ``maq_api.scheduling.context.ContextDelivery``."""

    sent: bool
    detail: str
    seq: int | None = None
    digest: str | None = None


class EaContextSender:
    def __init__(self, database: Database, gateway: EaGateway) -> None:
        self.database, self.gateway = database, gateway

    @property
    def configured(self) -> bool:
        return self.gateway.writable

    def send_now(self, body: Mapping[str, Any]) -> ContextDelivery:
        if not self.gateway.writable:
            return ContextDelivery(False, "the gateway admin route is not configured")
        symbol = str(body.get("symbol") or "")
        with self.database.session() as db:
            if symbol not in service.hybrid_symbols(db):
                return ContextDelivery(False, f"no active HYBRID EA assignment for {symbol or '?'}")
        try:
            answer = service.deliver_context(self.gateway, dict(body))
        except service.EaError as error:
            return ContextDelivery(False, f"refused by the api: {error.code}")
        if not answer.ok:
            code = answer.body.get("code") or answer.body.get("error") or answer.status
            return ContextDelivery(False, f"refused by the gateway: {code}")
        return ContextDelivery(True, "delivered", answer.body.get("seq"), answer.body.get("digest"))

    async def send_context(self, body: Mapping[str, Any]) -> ContextDelivery:
        return await asyncio.to_thread(self.send_now, body)

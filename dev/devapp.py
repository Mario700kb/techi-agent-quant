"""Development app factory (DEV ONLY; `dev/techi-dev up`): the real API with a simulated MT5 DEMO terminal.

It refuses to start unless it is clearly the dev environment: a ``*_dev`` database, no gateway URL and the
paid-analysis ceiling off, so no production database, broker or paid AI provider can be reached from here.
"""

from __future__ import annotations

import math
import os
import random
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from sqlalchemy.engine import make_url

from maq_api.app import create_app
from maq_api.settings import ApiSettings


def _dev_secret(path: str, make: Callable[[], bytes]) -> None:
    file = Path(path)
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(make())
        file.chmod(0o600)


def _simulated_broker() -> Callable[[], Any]:
    from maq_brokers.mt5 import Mt5Broker
    from tests.fakes.mt5_server import SimulatedTerminal

    class LiveTerminal(SimulatedTerminal):
        """Quotes follow the wall clock with a small random walk (synthetic data, never a market)."""

        def symbol_info_tick(self, symbol: str) -> Any:
            self.now = datetime.now(UTC)
            info = self.symbols.get(symbol)
            if info is not None:
                step = info["ask"] * 0.00005 * random.uniform(-1, 1)  # noqa: S311 - synthetic quotes
                spread = info["ask"] - info["bid"]
                info["bid"] = round(info["bid"] + step, 5)
                info["ask"] = round(info["bid"] + spread, 5)
            return super().symbol_info_tick(symbol)

    terminal = LiveTerminal(now=datetime.now(UTC))
    terminal.add_symbol("XAUUSD", bid=2650.10, ask=2650.45, digits=2, point=0.01)
    terminal.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    start = int(datetime.now(UTC).timestamp()) - 300 * 200
    terminal.set_rates("XAUUSD", [2650 + 3 * math.sin(i / 9) for i in range(200)], start=start)
    terminal.set_rates(
        "EURUSD", [1.085 + 0.0004 * math.sin(i / 7) for i in range(200)], start=start
    )
    return lambda: Mt5Broker(terminal)


def make() -> FastAPI:
    _dev_secret(os.environ["MAQ_API_KEK_FILE"], lambda: secrets.token_bytes(32))
    _dev_secret(os.environ["MAQ_API_SESSION_KEY_FILE"], lambda: secrets.token_hex(32).encode())
    settings = ApiSettings.from_env()
    database = make_url(settings.database_url).database or ""
    if not database.endswith("_dev") or settings.gateway_url or settings.paid_analysis_enabled:
        raise SystemExit(
            "dev/devapp.py runs only against a *_dev database, without a gateway and with paid analysis off"
        )
    simulated = os.environ.get("TECHI_DEV_SIMULATED_MT5", "1") == "1"
    broker = _simulated_broker() if simulated else None
    return create_app(settings, broker_factory=broker, behind_proxy=False)

"""CH-2: ISOLATED visual acceptance of the two trading chart pages (synthetic prices near 1000; opt-in, never in CI).

Two real gateway apps with simulated DEMO terminals, one per engine, and the real app with its background tasks.

TECHI_BROWSER_ACCEPTANCE=1 TECHI_PLAYWRIGHT_CORE=<.../playwright-core> TECHI_ACCEPTANCE_OUT=<dir> \
    uv run pytest packages/maq-api/tests/test_charts_browser_acceptance.py
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import uvicorn
from fastapi.testclient import TestClient

from maq_api.app import create_app
from maq_api.db.models import (
    BrokerAccount,
    DashboardSetting,
    ScalpPosition,
    SignalPaperTrade,
    TerminalAccountBinding,
)
from maq_api.market_source import EA_SCALPING
from maq_api.scalping import ledger, protocol
from maq_api.security import totp
from maq_api.services.signal_paper import SIZING_VERSION

from .scalping_support import CONFIG, activate, bind_terminal
from .test_api_gateway_link import TOKEN, FakeGateway, free_port, make_terminal

pytestmark = pytest.mark.skipif(os.environ.get("TECHI_BROWSER_ACCEPTANCE") != "1",
                                reason="isolated browser acceptance: opt-in (TECHI_BROWSER_ACCEPTANCE=1)")  # fmt: skip
ROOT = Path(__file__).resolve().parents[3]
SCRIPT = Path(__file__).parent / "browser" / "fusion2.cjs"
CLICKS = Path(__file__).parent / "browser" / "charts.cjs"
DTYPE = [("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"), ("tick_volume", "i8"), ("spread", "i4"), ("real_volume", "i8")]


def price(minutes: float) -> float:
    return 1000 + 6 * math.sin(minutes / 95) + 1.5 * math.sin(minutes / 11)


def gateway(login: int, now: datetime, spread: float, shift: float) -> FakeGateway:
    """One simulated terminal whose bars fit every timeframe it is asked for."""
    sim = make_terminal()
    sim.account = {**sim.account, "login": login, "server": "Sim-Demo"}
    sim.add_symbol("XAUUSD.a", bid=price(0) + shift, ask=price(0) + shift + spread, digits=2, point=0.01)
    from tests.fakes import mt5 as c

    lengths = {getattr(c, f"TIMEFRAME_{k}"): m for k, m in {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}.items()}

    def rates(_symbol: str, timeframe: int, start_pos: int, count: int) -> Any:
        step = lengths[timeframe]
        opening = int(now.timestamp()) // (60 * step) * (60 * step)
        rows = []
        for n in range(start_pos + count - 1, start_pos - 1, -1):
            at = -(n * step) - (int(now.timestamp()) - opening) / 60
            points = [price(at + step * k / 4) + shift for k in range(5)]
            rows.append((opening - n * step * 60, points[0], max(points) + 0.2, min(points) - 0.2, points[-1], 100, 20, 0))
        return np.array(rows, dtype=DTYPE)

    sim.copy_rates_from_pos = rates  # type: ignore[method-assign]
    made = FakeGateway(sim, free_port(), f"{login}-{TOKEN}")
    made.start()
    return made


def seed(ctx: Any, now: datetime, earlier: bool = False) -> None:
    """``earlier``: two positions of a protocol 1 experiment before, priced by primary and stored as v03.26.x did (no terminal)."""
    with ctx.database.session() as db:
        primary = BrokerAccount(label="synthetic standard", server="Sim-Demo", login="77770361", account_kind="demo", account_type="standard",
                                is_active=True, status="connected")  # fmt: skip
        db.add(primary)
        db.flush()
        db.add(TerminalAccountBinding(terminal_id="primary", account_id=primary.id, bound_at=now - timedelta(days=9), reason="synthetic"))
        bind_terminal(db, server="Sim-Demo")
        if earlier:
            old = activate(db, CONFIG, now - timedelta(hours=8), protocol_sha256=protocol.PROTOCOL_V1_SHA256).experiment_id
            for n, (ago, side) in enumerate(((290, "BUY"), (262, "SELL"))):
                opened, entry, sign = now - timedelta(minutes=ago), price(-ago) + 40, 1 if side == "BUY" else -1
                db.add(ScalpPosition(id=f"p{n}", experiment_id=old, signal_id=f"old{n}", strategy="pullback", instrument="XAUUSD", side=side, status="closed", slot=1,
                                     volume=0.1, stop_distance=2.0, target_distance=3.0, risk_money=20.0, reward_risk=1.5, money_per_price=10.0, margin=50.0,
                                     signal_bid=entry, signal_ask=entry, signal_quote_time=opened, reserved_at=opened, reserve_expires_at=opened, entry_price=entry,
                                     stop_loss=entry - 2 * sign, take_profit=entry + 3 * sign, opened_at=opened, expires_at=opened + timedelta(minutes=15),
                                     closed_at=opened + timedelta(minutes=8), exit_price=entry + sign, close_reason="expired", net=10.0, gross=10.0, commission=0.0,
                                     evidence="reliable", max_gap_seconds=2.0, observations=50, last_observed_at=opened, last_bid=entry, last_ask=entry,
                                     details={"broker_server": "Sim-Demo"}))  # fmt: skip
        activate(db, CONFIG, now - timedelta(hours=4, minutes=10))
        row = ledger.account(db)
        assert row is not None
        own = {"terminal_id": EA_SCALPING, "broker_server": "Sim-Demo", "account_login_masked": "*****870"}
        for n, (ago, held, side, reason, evidence) in enumerate((
                (150, 9, "BUY", "take_profit", "reliable"), (118, 14, "SELL", "stop_loss", "reliable"), (84, 11, "BUY", "gap_unresolved", "inconclusive"),
                (55, 6, "SELL", "daily_breaker", "administrative"), (6, None, "BUY", None, None))):  # fmt: skip
            opened, sign = now - timedelta(minutes=ago), 1 if side == "BUY" else -1
            entry = price(-ago)
            closed = opened + timedelta(minutes=held) if held else None
            exit_ = price(-ago + held) if held else None
            net = None if exit_ is None else round(sign * (exit_ - entry) * 10, 2)
            db.add(ScalpPosition(id=f"s{n}", experiment_id=row.experiment_id, signal_id=f"sig{n}", strategy=("breakout", "pullback", "reversion")[n % 3],
                                 instrument="XAUUSD", side=side, status="closed" if held else "open", slot=1, volume=0.1, stop_distance=2.0, target_distance=3.0,
                                 risk_money=20.0, reward_risk=1.5, money_per_price=10.0, margin=50.0, signal_bid=entry, signal_ask=entry, signal_quote_time=opened,
                                 reserved_at=opened, reserve_expires_at=opened, entry_price=entry, stop_loss=entry - 2 * sign, take_profit=entry + 3 * sign,
                                 opened_at=opened, expires_at=opened + timedelta(minutes=15), closed_at=closed, exit_price=exit_, close_reason=reason, net=net,
                                 gross=net, commission=0.0, evidence=evidence, max_gap_seconds=2.0, observations=50, last_observed_at=opened, last_bid=entry,
                                 last_ask=entry, details={"broker_server": "Sim-Demo", "source": own, "notes": ["unobserved_gap"] if evidence == "inconclusive" else []}))  # fmt: skip
            row.balance += net or 0.0
            ledger.event(db, opened, "decision", "accepted", details={"strategy": "breakout", "side": side})
            ledger.event(db, opened - timedelta(minutes=12), "decision", "refused", code="same_price_entry", details={"strategy": "pullback", "side": side})
        row.peak_balance = max(row.balance, 10_000.0) + 50
        for n, (ago, held, side, reason) in enumerate(((1500, 240, "BUY", "take_profit"), (900, 200, "SELL", "stop_loss"), (420, 180, "BUY", "expired"), (90, None, "SELL", None))):
            opened, sign = now - timedelta(minutes=ago), 1 if side == "BUY" else -1
            entry = price(-ago)
            exit_ = price(-ago + held) if held else None
            facts: dict[str, Any] = {"sizing_version": SIZING_VERSION, "tick_size": 0.01, "tick_value_used": 1.0, "quote_provenance": {"broker_server": "Sim-Demo", "account_login_masked": "*****361"}}
            if n != 1:  # the second one is a legacy row without an exit record
                facts["exit_evidence"] = {"server_changed": False}
            db.add(SignalPaperTrade(id=f"i{n}", engine="mt5", instrument="XAUUSD", side=side, volume=0.1, entry_price=entry, stop_loss=entry - 6 * sign,
                                    take_profit=entry + 9 * sign, risk_money=60.0, opened_at=opened, expires_at=now + timedelta(hours=9), status="closed" if held else "open",
                                    closed_at=opened + timedelta(minutes=held) if held else None, exit_price=exit_, close_reason=reason,
                                    profit=round(sign * (exit_ - entry) * 10, 2) if exit_ else None, details=facts))  # fmt: skip


def browse(make_client: Callable[..., TestClient], tmp_path: Path, language: str, script: Path, pages: list[dict[str, Any]], shift: float,
           earlier: bool = False) -> dict[str, Any]:  # fmt: skip
    """The served app with its background tasks and both gateways; runs one browser script and returns its answer."""
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    first, second = gateway(77770361, now, 0.35, shift), gateway(99990870, now, 0.08, 0.1 if not shift else 0.0)
    (tmp_path / "token").write_text(second.token)
    (tmp_path / "token").chmod(0o600)
    (tmp_path / "gw.json").write_text(json.dumps({"terminals": [{"terminal_id": EA_SCALPING, "url": second.url, "token_file": str(tmp_path / "token")}]}))
    port = free_port()
    client = make_client(background_tasks=False, gateway_url=first.url, gateway_token=first.token, terminal_gateways_file=str(tmp_path / "gw.json"),
                         terminal_market_data=(EA_SCALPING,), scalping_paper=True, allowed_hosts=("testserver", "localhost", "127.0.0.1"),
                         port=port, static_dir=ROOT / "dashboard" / "dist")  # fmt: skip
    ctx = client.app.state.context  # type: ignore[attr-defined]
    seed(ctx, now, earlier)
    served = create_app(replace(client.app.state.settings, background_tasks=True))  # type: ignore[attr-defined]
    prefs = client.get("/api/v1/settings").json()["preferences"]
    with ctx.database.session() as db:
        db.merge(DashboardSetting(key="preferences", value={**prefs, "language": language}))
    server = uvicorn.Server(uvicorn.Config(served, host="127.0.0.1", port=port, lifespan="on", log_level="error"))
    ctx = served.state.context
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not (server.started and ctx.monitor.snapshot.quotes and ctx.markets.monitor(EA_SCALPING).snapshot.quotes):
            time.sleep(0.1)
        ctx.markets.refresh_types(ctx.database)
        operator = client.operator  # type: ignore[attr-defined]
        out = Path(os.environ.get("TECHI_ACCEPTANCE_OUT", str(tmp_path)))
        cfg = {"base": f"http://localhost:{port}", "username": operator.username, "password": operator.password, "secret_hex": operator.secret.hex(),
               "last_step": totp.current_step(), "out": str(out), "pages": pages}  # fmt: skip
        (tmp_path / "cfg.json").write_text(json.dumps(cfg))
        done = subprocess.run(["node", str(script), str(tmp_path / "cfg.json")], capture_output=True, text=True, timeout=180, check=False)
        assert done.returncode == 0, done.stderr[-1500:]
        return dict(json.loads(done.stdout))
    finally:
        server.should_exit = True
        thread.join(15)
        first.stop()
        second.stop()


@pytest.mark.parametrize("language", ["sq", "en"])
def test_both_chart_pages(make_client: Callable[..., TestClient], tmp_path: Path, language: str) -> None:
    pages = [{"route": f"/charts/{p}", "regions": [name], "name": f"charts-{p}-{language}{tag}", **({"width": width} if width else {})}
             for p, name in (("intraday", "Intraday PAPER"), ("scalping", "Scalping Experimental PAPER")) for tag, width in (("", 0), ("-mobile", 390))]  # fmt: skip
    answer = browse(make_client, tmp_path, language, SCRIPT, pages, 0.0)
    assert answer["problems"] == [] and len(answer["pages"]) == 4


def test_each_protocol_is_drawn_on_its_own_terminal_and_the_mouse_selects(make_client: Callable[..., TestClient], tmp_path: Path) -> None:
    """Primary quotes 40 higher here: a position on the other terminal's candles would be far off."""
    answer = browse(make_client, tmp_path, "en", CLICKS, [], 40.0, earlier=True)
    assert answer["problems"] == []
    own, old = answer["ea_scalping"], answer["primary"]
    assert {t[0] for t in own["trades"]} == {"s"} and {t[0] for t in old["trades"]} == {"p"} and len(old["trades"]) == 2
    assert answer["requests"]["before"] == ["ea-scalping"] and "primary" in answer["requests"]["after"]
    assert answer["catching_labels"] == [] and answer["covered"] == []
    assert answer["click"] == {"selected": answer["clicked"], "pressed": "true"} and answer["tap"] == answer["clicked"]
    assert answer["double_tap"] == answer["clicked"] and answer["before_drag"] is None
    assert answer["drag_selected"] is None and answer["keyboard"] is True and answer["row"]["terminal"] == "primary"

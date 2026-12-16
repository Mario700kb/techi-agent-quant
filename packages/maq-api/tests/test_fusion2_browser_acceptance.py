"""AI Fusion 2.0 / 2.1: ISOLATED visual acceptance of the dashboard (synthetic data; opt-in, never in CI).

TECHI_BROWSER_ACCEPTANCE=1 TECHI_PLAYWRIGHT_CORE=<.../playwright-core> TECHI_ACCEPTANCE_OUT=<dir> \
    uv run pytest packages/maq-api/tests/test_fusion2_browser_acceptance.py
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from maq_api.db.models import DashboardSetting, ShadowExperiment, Signal, SignalPaperTrade
from maq_api.fusion2 import activation, shadow
from maq_api.scheduling import settings as modes
from maq_api.security import totp
from maq_api.services.analysis_schedule import MT5_PROFILE
from maq_api.services.market import QuoteState
from maq_api.status import ConnectionState

from .test_fusion2_integration import ALL, Desk, reauth, record_run
from .test_fusion21 import advise, cycle

pytestmark = pytest.mark.skipif(os.environ.get("TECHI_BROWSER_ACCEPTANCE") != "1",
                                reason="isolated browser acceptance: opt-in (TECHI_BROWSER_ACCEPTANCE=1)")  # fmt: skip
ROOT = Path(__file__).resolve().parents[3]
SCRIPT = Path(__file__).parent / "browser" / "fusion2.cjs"
LANGUAGES = {"en": ["AI Fusion overview", "Decision funnel", "Position intelligence", "Local plans",
                    "Controlled activation", "Performance and cost evidence", "Agent operations",
                    "Shadow and operating profiles"],
             "sq": ["Përmbledhja e AI Fusion", "Gypi i vendimeve", "Pasqyra e pozicionit", "Planet lokale",
                    "Aktivizimi i kontrolluar", "Rezultati dhe evidenca e kostove", "Puna e agjentëve",
                    "Shadow dhe profilet e punës"]}  # fmt: skip


def story(desk: Desk, experimental: bool) -> None:
    """Closed trades with different exits, an open position with later analyses, and (experimental) two plans."""
    market, limit = {"type": "market", "price": None}, {"type": "limit", "price": 995.0}
    desk.clock -= timedelta(hours=9)
    for i, path in enumerate(
        [(1012.0, 1031.0), (995.0, 988.0), (1003.0,), (1032.0,), (989.0,), (1004.0,)]
    ):
        record_run(desk, limit if i == 1 else market, action="BUY")
        desk.open()
        for bid in path:
            desk.poll(bid, seconds=600)
        if len(path) == 1 and 990 < path[0] < 1030:
            desk.poll(path[0], seconds=3600)
        record_run(desk, market, action="HOLD")
    if experimental:
        with desk.ctx.database.session() as session:
            session.add(DashboardSetting(key=MT5_PROFILE.config_key, value={"enabled": True, "max_runs_per_day": 44}))
            session.add(DashboardSetting(key=modes.SETTINGS_KEY, value={"dry_run": False}))
        body = {"plan_sha256": activation.plan_sha256(), "data_use_confirmed": True, **reauth(desk.client)}
        assert desk.client.post("/api/v1/fusion2/activation/start", json=body).status_code == 201
        for i in range(activation.PARALLEL_CHECKPOINT):
            cycle(desk, datetime.now(UTC) + timedelta(seconds=i + 1))
        activation.tick(desk.ctx)
        with desk.ctx.database.session() as session:  # the first pass used the real clock, the story its own
            for row in session.scalars(select(ShadowExperiment)):
                session.execute(update(ShadowExperiment).where(ShadowExperiment.key == row.key)
                                .values(observation_start=desk.clock))  # fmt: skip
        for key in (shadow.EXIT_EXPERIMENT, shadow.TRAIL_EXPERIMENT, shadow.AI_EXPERIMENT):
            desk.start(key)
    desk.clock += timedelta(seconds=1)
    run = record_run(desk, limit)
    trade = desk.open()
    with desk.ctx.database.session() as session:
        row = session.get(SignalPaperTrade, trade)
        assert row is not None
        row.run_id = run
    for bid in (1001.0, 1004.0, 1002.0):
        desk.poll(bid)
    if experimental:
        advise(desk, "PROTECT", protection={"kind": "breakeven"})
        desk.poll(1004.0)
        advise(desk, "KEEP")
    record_run(desk, market, action="HOLD")


@pytest.mark.parametrize(("language", "experimental"), [("sq", False), ("en", True)])
def test_visual_acceptance(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                           language: str, experimental: bool) -> None:  # fmt: skip
    port = 18771 + experimental
    client = make_client(background_tasks=False, fusion2_capabilities=ALL if experimental else frozenset(),
                         allowed_hosts=("testserver", "localhost", "127.0.0.1"), port=port,
                         static_dir=ROOT / "dashboard" / "dist")  # fmt: skip
    real = client.app.state.context.monitor  # type: ignore[attr-defined]
    desk = Desk(client, monkeypatch)
    story(desk, experimental)
    last = desk.monitor.snapshot.quotes[
        "XAUUSD"
    ]  # the app's own monitor, holding the last synthetic quote
    real.snapshot.state = ConnectionState.CONNECTED
    now = datetime.now(UTC)
    real.snapshot.quotes["XAUUSD"] = QuoteState("XAUUSD", "XAUUSD", last.bid, last.ask, now, now)
    monkeypatch.setattr(desk.ctx, "monitor", real)
    prefs = client.get("/api/v1/settings").json()["preferences"]
    with desk.ctx.database.session() as session:
        session.merge(DashboardSetting(key="preferences", value={**prefs, "language": language}))
    monkeypatch.setattr("maq_api.context.datetime", datetime)  # the story's clock ends here
    server = uvicorn.Server(
        uvicorn.Config(client.app, host="127.0.0.1", port=port, lifespan="off", log_level="error")
    )  # type: ignore[arg-type]
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    with desk.ctx.database.session() as session:  # AF21-08: a pre-approved decision that the final entry check refused
        signal = session.scalars(select(Signal).where(Signal.research_action == "BUY").order_by(Signal.created_at)).first()
        assert signal is not None
        session.execute(update(SignalPaperTrade).where(SignalPaperTrade.run_id == signal.run_id).values(run_id=None))
        signal.run.provenance = {**(signal.run.provenance or {}), "paper_trade": {
            "opened": False, "reason": "reward/risk 0.69 below the minimum 1", "reason_code": "reward_risk_below_minimum",
            "facts": {"proposed_stop_distance": 6.0, "effective_stop_distance": 17.46, "target_distance": 12.0,
                      "reward_risk": 0.69, "min_reward_risk": 1.0}}}  # fmt: skip
        refused = signal.id
    out = Path(os.environ.get("TECHI_ACCEPTANCE_OUT", str(tmp_path)))
    names = LANGUAGES[language]
    tag = f"{'experimental' if experimental else 'production-defaults'}-{language}"
    operator = client.operator  # type: ignore[attr-defined]
    cfg = {"base": f"http://localhost:{port}", "username": operator.username, "password": operator.password,
           "secret_hex": operator.secret.hex(), "last_step": totp.current_step(), "out": str(out),
           "pages": [{"route": "/signals", "regions": names[:2], "name": f"{tag}-signals"},
                     {"route": "/trading", "regions": names[2:4], "name": f"{tag}-trading"},
                     {"route": "/diagnostics", "regions": names[4:], "name": f"{tag}-diagnostics"},
                     {"route": "/diagnostics", "regions": names[4:5], "name": f"{tag}-diagnostics-mobile", "width": 390},
                     {"route": "/signals", "regions": names[:1], "name": f"{tag}-signals-mobile", "width": 390},
                     {"route": "/trading", "regions": names[2:3], "name": f"{tag}-trading-mobile", "width": 390},
                     {"route": f"/signals/{refused}", "dialog": True, "regions": [], "name": f"{tag}-refused-signal"},
                     {"route": f"/signals/{refused}", "dialog": True, "regions": [], "name": f"{tag}-refused-signal-mobile",
                      "width": 390}]}  # fmt: skip
    config = (
        tmp_path / "browser.json"
    )  # holds the synthetic test secret: stays in the temporary directory
    config.write_text(json.dumps(cfg), encoding="utf-8")
    try:
        done = subprocess.run(["node", str(SCRIPT), str(config)], capture_output=True, text=True, timeout=300,
                              check=False)  # fmt: skip
    finally:
        server.should_exit = True
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["problems"] == []
    assert len(result["pages"]) == 13

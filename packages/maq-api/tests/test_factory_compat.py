"""ic2b-compat (rollback target of SF-2C v03): this build does not know the v0.3 format; a
REGISTERED v0.3 version (the exact row a v03 build writes) must not break the Strategy Factory."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import FactoryStrategyVersion, FactoryTrial
from maq_api.factory import evidence
from maq_api.factory.registry import register

V03 = json.loads((Path(__file__).parent / "data" / "sf2c_v03_registered_spec.json").read_text())


def test_a_registered_v03_is_listed_as_unreadable_and_v02_keeps_working(
    make_client: Callable[..., TestClient], settings: Any, monkeypatch: pytest.MonkeyPatch, capsys: Any,
) -> None:  # fmt: skip
    from maq_api.cli import main

    client = make_client()
    ctx = client.app.state.context  # type: ignore[attr-defined]
    with ctx.database.session() as db:
        v02, _ = register(db, Path(ctx.settings.config_dir), "SF-XAU-M5-MOM-001.v0.2.yaml", "op")
        v02_id = v02.id
        db.add(FactoryStrategyVersion(id=V03["version_id"], strategy_id="SF-XAU-M5-MOM-001", version_label="0.3",
                                      status="RESEARCH", engine="agent_quant_mt5", instrument="XAUUSD",
                                      timeframe="M5", spec=V03["spec"], source_file="SF-XAU-M5-MOM-001.v0.3.yaml",
                                      registered_by="op"))  # fmt: skip
        db.flush()
        # evidence a v03 build would record for v0.3 (a kind this build does not know)
        evidence.append_trial(db, version_id=V03["version_id"], dataset_id=None, kind="evidence_spread_profile",
                              settings={"server": "ICMarketsSC-Demo"}, result={"profile": {}}, verdict="PASS")  # fmt: skip
        assert db.query(FactoryTrial).count() == 1
    listed = client.get("/api/v1/factory/strategies")
    assert listed.status_code == 200
    rows = {v["version_id"]: v for v in listed.json()["versions"]}
    assert (
        rows[V03["version_id"]]["readable"] is False
        and rows[V03["version_id"]]["backtest_ready"] is False
    )
    assert "readable" not in rows[v02_id] and rows[v02_id]["version"] == "0.2"
    assert client.get(f"/api/v1/factory/versions/{V03['version_id']}").status_code == 409
    assert client.get(f"/api/v1/factory/versions/{v02_id}").status_code == 200
    with ctx.database.session() as db:
        with pytest.raises(evidence.EvidenceError, match="cannot read version"):
            evidence.status(db, V03["version_id"])
        assert evidence.status(db, v02_id)["backtest_ready"] is False  # v0.2 unaffected
    monkeypatch.setenv("MAQ_API_DATABASE_URL", settings.database_url)
    monkeypatch.setattr(sys, "argv", ["maq-api"])
    assert main(["factory", "status", "--version", V03["version_id"]]) == 2
    assert "cannot read version" in capsys.readouterr().err
    assert main(["factory", "status", "--version", v02_id]) == 0

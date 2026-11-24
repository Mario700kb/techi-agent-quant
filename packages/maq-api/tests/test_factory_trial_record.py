"""Recording a backtest trial (operator decision 2026-11-24: prepare the registration of
trial_v031_IC_001 with integrity and duplicate checks). Synthetic data only."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import BrokerAccount, FactoryTrial
from maq_api.factory import backtest, evidence, mt5_export
from maq_api.factory.registry import register

from .test_factory_evidence import _record_quotes, export_bytes
from .test_factory_sf2c import WEEK, tick_lines

V031 = "SF-XAU-M5-MOM-001.v0.3.1.yaml"
SERVER = "Test-Demo"
RULE = "fixed_+02"


def _ready(make_client: Callable[..., TestClient]) -> tuple[TestClient, str, bytes, dict[str, int]]:
    """v0.3.1 with every evidence row of one server: backtest-ready there."""
    client = make_client()
    ctx = client.app.state.context  # type: ignore[attr-defined]
    data, quotes = export_bytes(n=2500)
    with ctx.database.session() as db:
        version, _ = register(db, Path(ctx.settings.config_dir), V031, "op")
        # C-07: the gateway's active DEMO account is on the export's server, with its quotes
        db.add(BrokerAccount(label="gw", server=SERVER, login="1000001", account_kind="demo",
                             is_active=True, status="connected"))  # fmt: skip
        _record_quotes(db, quotes)
        mt5 = evidence.mt5_evidence(db, version.id, data, "op")
        costs = evidence.broker_costs(db, version.id, server=SERVER, commission_per_lot=0.0, currency="USD",
                                      source="broker contract page, test", operator="op")  # fmt: skip
        tz = evidence.timezone_rule(db, version.id, server=SERVER, rule=RULE, source="broker statement, test",
                                    operator="op")  # fmt: skip
        sp = evidence.spread_profile_evidence(db, version.id, tick_lines(WEEK), server=SERVER, account_type="standard",
                                              representativeness="confirmed", source="live quote log, test",
                                              operator="op")  # fmt: skip
        assert evidence.status(db, version.id, SERVER)["backtest_ready"] is True
        ids = {"indicators": mt5["indicators"]["trial"], "bid_basis": mt5["bid_basis"]["trial"],
               "timezone": tz.id, "costs": costs.id, "spread_profile": sp.id}  # fmt: skip
        return client, version.id, data, ids


def _trial_file(client: TestClient, version: str, data: bytes, ids: dict[str, int]) -> bytes:
    """What tools/factory/run_backtest.py writes, from the recorded rows (seeds kept small)."""
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        from maq_api.db.models import FactoryStrategyVersion
        from maq_api.factory.spec import load

        row = db.get(FactoryStrategyVersion, version)
        sp = db.get(FactoryTrial, ids["spread_profile"])
        assert row is not None and sp is not None
        trial = backtest.run_trial(load(row.spec), version, mt5_export.parse(data), server=SERVER,
                                   status=evidence.status(db, version, SERVER), rule=RULE,
                                   profile_result=sp.result or {}, profile_server=SERVER, commission_per_lot=0.0,
                                   swap_long_points=-45.5, swap_short_points=33.0, code_commit="test", seeds=3)  # fmt: skip
    trial["inputs"] = {"snapshot_sha256": "c" * 64, "operator_approval": "operator, test approval",
                       "evidence_trials": ids}  # fmt: skip
    return json.dumps(trial, indent=1, sort_keys=True, default=str).encode()


def _record(client: TestClient, version: str, raw: bytes, **kw: Any) -> dict[str, Any]:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        args: dict[str, Any] = {"expected_sha256": hashlib.sha256(raw).hexdigest(),
                                "source": "operator decision 2026-11-24, report sha test", "operator": "op", **kw}  # fmt: skip
        return evidence.record_backtest_trial(db, version, raw, **args)[1]


def test_a_trial_is_recorded_once_verbatim_and_counts_towards_n(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, ids = _ready(make_client)
    raw = _trial_file(client, version, data, ids)
    out = _record(client, version, raw)
    assert out["verdict"] in ("PASS", "FAIL", "INCONCLUSIVE") and out["runs"] == 15
    assert out["chain_before"]["ok"] is True and out["dsr_basis"] == "full trial N"
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        row = db.scalars(select(FactoryTrial).where(FactoryTrial.kind == "backtest")).one()
        assert row.result == json.loads(raw) and row.dataset_id == mt5_export.parse(data).sha256
        assert row.settings["trial_sha256"] == hashlib.sha256(raw).hexdigest()
        assert evidence.verify_chain(db) == {
            "rows": 6,
            "ok": True,
            "first_bad": None,
            "head": row.row_hash,
        }
        # N for the next trial: every run of every recorded trial of the strategy id
        prior = evidence.prior_backtest_sharpes(db, "SF-XAU-M5-MOM-001")
        assert prior == [r["out_of_sample"]["daily_sharpe"] for r in json.loads(raw)["runs"]]
        assert evidence.prior_backtest_sharpes(db, "SF-OTHER-001") == []
        assert evidence.status(db, version, SERVER)["backtest_ready"] is True  # evidence untouched
    with pytest.raises(evidence.EvidenceError, match="already recorded"):
        _record(client, version, raw)
    # the same evaluation under other bytes is the same trial
    other = json.dumps(json.loads(raw), sort_keys=True).encode()
    with pytest.raises(evidence.EvidenceError, match="same evaluation is already recorded"):
        _record(client, version, other)


def test_a_trial_that_does_not_match_the_records_is_refused(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, ids = _ready(make_client)
    raw = _trial_file(client, version, data, ids)
    trial = json.loads(raw)

    def bad(change: Callable[[dict[str, Any]], None], match: str) -> None:
        t = json.loads(raw)
        change(t)
        with pytest.raises(evidence.EvidenceError, match=match):
            _record(client, version, json.dumps(t).encode())

    with pytest.raises(evidence.EvidenceError, match="sha256 is"):
        _record(client, version, raw, expected_sha256="0" * 64)
    flipped = "PASS" if trial["verdict"] != "PASS" else "FAIL"
    bad(lambda t: t.update(verdict=flipped), "does not follow its gate runs")
    bad(lambda t: t["runs"][0].update(verdict="PASS" if t["runs"][0]["verdict"] != "PASS" else "FAIL"),
        "run 1: its verdict does not follow its gates")  # fmt: skip
    bad(lambda t: t.update(holdout="evaluated"), "never contains the hold-out")
    bad(lambda t: t.update(dataset="e" * 64), "dataset is not registered")
    bad(lambda t: t.update(server="Other-Demo"), "not 'Other-Demo'|belongs to server")
    bad(lambda t: t.update(profile_sha256="f" * 64), "another profile")
    bad(lambda t: t.update(rule="fixed_+03"), "another rule")
    bad(lambda t: t["inputs"]["evidence_trials"].update(costs=ids["timezone"]), "evidence costs")
    bad(lambda t: t.update(version_id="a" * 64), "not --version")
    bad(lambda t: t.pop("runs"), "missing runs")
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        assert not db.scalars(select(FactoryTrial).where(FactoryTrial.kind == "backtest")).all()


def test_the_host_command_checks_everything_and_writes_only_with_execute(
    make_client: Callable[..., TestClient],
    settings: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    from maq_api.cli import main

    client, version, data, ids = _ready(make_client)
    raw = _trial_file(client, version, data, ids)
    sha = hashlib.sha256(raw).hexdigest()
    monkeypatch.setenv("MAQ_API_DATABASE_URL", settings.database_url)

    def run(*extra: str) -> int:
        monkeypatch.setattr(sys, "stdin", type("S", (), {"buffer": io.BytesIO(raw)})())
        return main(["factory", "record-trial", "--version", version, "--source", "operator decision, test",
                     *extra])  # fmt: skip

    assert run() == 2  # no --trial-sha256
    capsys.readouterr()
    assert run("--trial-sha256", sha) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] is True and dry["chain_before"]["ok"] is True
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        assert not db.scalars(select(FactoryTrial).where(FactoryTrial.kind == "backtest")).all()
    assert run("--trial-sha256", sha, "--execute") == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is False
    assert run("--trial-sha256", sha, "--execute") == 2  # a duplicate is refused
    assert "already recorded" in capsys.readouterr().err
    assert main(["factory", "verify-chain", "--version", version]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

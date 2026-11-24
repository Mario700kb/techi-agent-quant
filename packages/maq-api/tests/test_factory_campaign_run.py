"""Phase D end to end, MOCKED AI answers and SYNTHETIC market data only (no real AI call, no real
candidate backtest, no hold-out):

research -> AI generation -> validation -> dynamic registration -> evidence inheritance ->
freeze -> immutable snapshot -> offline campaign runner (resume, cancellation, lock) ->
atomic recording with the predetermined DSR basis -> ranking -> dashboard data."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import random
import statistics
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import FactoryTrial
from maq_api.factory import campaign as campaigns
from maq_api.factory import campaign_results as cr
from maq_api.factory import dynamic_registry, evidence, lifecycle, mt5_export, protocol

from .test_factory_generator import FakeModel, answer, proposal, run
from .test_factory_trial_record import raw, ready_version, record, trial_file

REPO = Path(__file__).resolve().parents[3]
PROGRAM = "SF-XAU-M5-MOM-001"


def _tool(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / "factory" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RUNNER = _tool("run_campaign")
CONTEXT = _tool("research_context")
HEAD = lambda: ("enginetest0000", True)  # noqa: E731 - the injected engine commit check


def campaign_ready(make_client: Callable[..., TestClient], tmp_path: Path, proposals: list[dict[str, Any]],
                   name: str = "camp-d") -> tuple[TestClient, Any, Path, Path]:  # fmt: skip
    """A frozen, snapshotted campaign over the synthetic export; returns the snapshot and export files."""
    client, version, data, base = ready_version(make_client)
    record(client, version, raw(trial_file(version, base)))  # the historical 15 configurations
    ctx = CONTEXT.build(mt5_export.parse(data), "fixed_+02")
    body = {"name": name, "program": PROGRAM, "instrument": "XAUUSD", "server": "Test-Demo",
            "account_type": "standard", "template_version_id": version, "research_context": ctx}  # fmt: skip
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        campaigns.create(s, json.dumps(body).encode(), "op")
    out = run(client, name, FakeModel(answer(*proposals)))
    assert out["kind"] == "completed"
    with db.session() as s:
        dynamic_registry.register_campaign(s, name, "op")
        campaigns.freeze(s, campaigns.get(s, name), "op")
        cr.take_snapshot(s, name, "enginetest0000", "op")
        stored = cr.snapshot_of(s, name)
    snap_file, export_file = tmp_path / "snapshot.json", tmp_path / "export.csv"
    snap_file.write_text(json.dumps(stored))
    export_file.write_bytes(data)
    return client, stored, snap_file, export_file


def three() -> list[dict[str, Any]]:
    return [
        proposal(),  # pullback
        proposal(family="trend_following", entries=[{"side": "buy", "all": [
            {"op": "gt", "left": "close", "right": "ema20"}, {"op": "gt", "left": "ema20", "right": "ema50"}]}],
            exits={"stop_loss_atr": 2.0, "take_profit_atr": 3.0, "max_bars": 36}),
        proposal(family="mean_reversion", entries=[{"side": "buy", "all": [  # almost never true: few trades
            {"op": "between", "left": "rsi14", "low": 0.5, "high": 1.0}]}],
            exits={"stop_loss_atr": 1.0, "take_profit_atr": 1.0, "max_bars": 6}),
    ]  # fmt: skip


def record_bundle(client: TestClient, name: str, bundle: Path) -> dict[str, Any]:
    data = bundle.read_bytes()
    with client.app.state.context.database.session() as s:  # type: ignore[attr-defined]
        return cr.record_campaign(s, name, data, expected_sha256=hashlib.sha256(data).hexdigest(),
                                  source="operator approval of the rehearsal, test", actor="op")  # fmt: skip


def test_the_complete_campaign_workflow_ends_in_a_recorded_ranked_result(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client, stored, snap_file, export_file = campaign_ready(make_client, tmp_path, three())
    snap = stored["snapshot"]
    assert (
        snap["historical_trial_count"] == 15
        and snap["planned_trial_count"] == 45
        and snap["dsr_basis_n"] == 60
    )
    assert len(snap["prior_sharpes"]) == 15 and snap["benchmark_seeds"] == {
        "first": 0,
        "count": 200,
    }
    assert snap["gate_scenarios"] == ["profile_base", "profile_stress", "flat_0.25"]
    assert {c["strategy_id"] for c in snap["candidates"]} and all(
        c["backtest_ready"] for c in snap["candidates"]
    )
    assert (
        snap["ai_provenance"][0]["model"] == "claude-opus-5-5"
        and snap["engine_commit"] == "enginetest0000"
    )
    summary = RUNNER.run(
        snap_file,
        export_file,
        tmp_path / "out",
        "operator approval of the rehearsal",
        head=HEAD,
        seeds=5,
    )
    assert summary["statuses"] == {"evaluated": 3, "abandoned": 0, "rejected": 0}
    result = record_bundle(client, "camp-d", Path(summary["bundle"]))
    assert result["dsr_basis_n"] == 60 and len(result["results"]) == 3
    assert (
        result["verdicts"]["PASS"] == 0
        and result["label"] == "NO QUALIFIED CANDIDATES"
        and result["ranking"] == []
    )
    assert any(
        r["verdict"] == "INCONCLUSIVE" for r in result["results"]
    )  # the rare-entry candidate: too few trades
    with client.app.state.context.database.session() as s:  # type: ignore[attr-defined]
        rows = [
            t
            for t in s.scalars(select(FactoryTrial).where(FactoryTrial.kind == "backtest"))
            if (t.settings or {}).get("campaign")
        ]
        assert len(rows) == 3 and {t.settings["dsr_evidence"]["n"] for t in rows} == {
            60
        }  # one basis for all
        for t in rows:
            assert (
                t.settings["snapshot_sha256"] == stored["sha256"]
                and t.verdict == t.settings["dsr_evidence"]["trial_verdict"]
            )
            assert t.result["inputs"]["snapshot_sha256"] == stored["sha256"]
            assert lifecycle.state(s, t.settings["candidate"]) == "backtested"
        assert evidence.verify_chain(s)["ok"] is True
        nxt = cr.program_history(s, PROGRAM)
        assert (
            nxt["historical_trial_count"] == 15 + 45
        )  # the next campaign starts from 60, never less
    body = client.get("/api/v1/factory/research").json()
    camp = next(c for c in body["campaigns"] if c["name"] == "camp-d")
    assert (
        camp["results"]["label"] == "NO QUALIFIED CANDIDATES"
        and camp["snapshot"]["dsr_basis_n"] == 60
    )
    assert all(v["eligibility"]["label"] == "NOT ELIGIBLE" for v in body["versions"])
    with pytest.raises(cr.CampaignRunError, match="already recorded"):
        record_bundle(client, "camp-d", Path(summary["bundle"]))


def test_an_interrupted_campaign_resumes_without_reevaluating_and_reproduces_exactly(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    _client, _stored, snap_file, export_file = campaign_ready(make_client, tmp_path, three())
    out = tmp_path / "out"
    seen: list[int] = []

    def stop_at_second(cid: int) -> None:
        seen.append(cid)
        if len(seen) == 2:
            raise RUNNER.Interrupted("simulated SIGINT")

    with pytest.raises(RUNNER.Interrupted):
        RUNNER.run(
            snap_file,
            export_file,
            out,
            "operator approval of the rehearsal",
            head=HEAD,
            seeds=5,
            on_candidate=stop_at_second,
        )
    journal = json.loads((out / "journal.json").read_text())
    assert journal["interrupted"] and len(journal["entries"]) == 1 and not (out / ".lock").exists()
    assert not (out / "campaign_results.json").exists()  # nothing is bundled while incomplete
    evaluated: list[int] = []
    resumed = RUNNER.run(snap_file, export_file, out, "operator approval of the rehearsal", head=HEAD, seeds=5,
                         on_candidate=evaluated.append)  # fmt: skip
    assert len(evaluated) == 2  # the first candidate was not evaluated again
    fresh = RUNNER.run(
        snap_file,
        export_file,
        tmp_path / "fresh",
        "operator approval of the rehearsal",
        head=HEAD,
        seeds=5,
    )
    a = json.loads(Path(resumed["bundle"]).read_text())["entries"]
    b = json.loads(Path(fresh["bundle"]).read_text())["entries"]
    assert [e["trial_sha256"] for e in a] == [
        e["trial_sha256"] for e in b
    ]  # deterministic reproduction


def test_the_runner_refuses_without_authorization_and_never_runs_twice(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    _client, _stored, snap_file, export_file = campaign_ready(make_client, tmp_path, three()[:1])
    approval = "operator approval of the rehearsal"
    with pytest.raises(RUNNER.RunnerError, match="operator approval"):
        RUNNER.run(snap_file, export_file, tmp_path / "o1", "ok", head=HEAD)
    with pytest.raises(RUNNER.RunnerError, match="engine must be commit"):
        RUNNER.run(snap_file, export_file, tmp_path / "o2", approval, head=lambda: ("other", True))
    with pytest.raises(RUNNER.RunnerError, match="clean tree"):
        RUNNER.run(
            snap_file,
            export_file,
            tmp_path / "o3",
            approval,
            head=lambda: ("enginetest0000", False),
        )
    tampered = json.loads(snap_file.read_text())
    tampered["snapshot"]["dsr_basis_n"] = 16  # an attempt to lower N after the fact
    bad = tmp_path / "tampered.json"
    bad.write_text(json.dumps(tampered))
    with pytest.raises(RUNNER.RunnerError, match="does not hash"):
        RUNNER.run(bad, export_file, tmp_path / "o4", approval, head=HEAD)
    other = tmp_path / "other.csv"
    other.write_bytes(export_file.read_bytes().replace(b"\n", b"\r\n", 1))
    with pytest.raises((RUNNER.RunnerError, mt5_export.ExportError)):
        RUNNER.run(snap_file, other, tmp_path / "o5", approval, head=HEAD)
    busy = tmp_path / "o6"
    busy.mkdir()
    (busy / ".lock").write_text("12345")  # another runner (or a crash) holds the directory
    with pytest.raises(RUNNER.RunnerError, match="another runner"):
        RUNNER.run(snap_file, export_file, busy, approval, head=HEAD, seeds=5)
    (busy / ".lock").unlink()  # the operator confirms no runner is active
    (busy / "candidate_1.json.tmp").write_text(
        "{partial"
    )  # a crash mid-write leaves only a temporary file
    assert (
        RUNNER.run(snap_file, export_file, busy, approval, head=HEAD, seeds=5)["statuses"][
            "evaluated"
        ]
        == 1
    )


def test_recording_refuses_partial_mismatched_or_stale_results(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client, _stored, snap_file, export_file = campaign_ready(make_client, tmp_path, three()[:2])
    summary = RUNNER.run(
        snap_file,
        export_file,
        tmp_path / "out",
        "operator approval of the rehearsal",
        head=HEAD,
        seeds=5,
    )
    good = json.loads(Path(summary["bundle"]).read_text())

    def attempt(bundle: dict[str, Any], match: str) -> None:
        path = tmp_path / "b.json"
        path.write_text(json.dumps(bundle, sort_keys=True))
        with pytest.raises(cr.CampaignRunError, match=match):
            record_bundle(client, "camp-d", path)

    attempt({**good, "entries": good["entries"][:1]}, "every frozen candidate")
    attempt(
        {
            **good,
            "entries": [*good["entries"][:1], {**good["entries"][1], "status": "interrupted"}],
        },
        "cannot be recorded",
    )
    attempt({**good, "snapshot_sha256": "0" * 64}, "another snapshot")
    attempt({**good, "engine_commit": "x"}, "engine commit")
    forged = json.loads(json.dumps(good))
    forged["entries"][0]["trial"]["runs"][0]["verdict"] = "PASS"
    attempt(forged, "does not follow its gates|does not hash")
    with (
        client.app.state.context.database.session() as s,
        pytest.raises(cr.CampaignRunError, match="sha256 is"),
    ):  # type: ignore[attr-defined]
        cr.record_campaign(
            s,
            "camp-d",
            Path(summary["bundle"]).read_bytes(),
            expected_sha256="0" * 64,
            source="test x",
            actor="op",
        )
    # stale evidence: the template records a newer cost profile after the snapshot
    from .test_factory_sf2c import WEEK, tick_lines

    with client.app.state.context.database.session() as s:  # type: ignore[attr-defined]
        evidence.spread_profile_evidence(s, campaigns.get(s, "camp-d").template_version_id,
                                         tick_lines(WEEK), server="Test-Demo", account_type="standard",
                                         representativeness="confirmed", source="a newer live quote log, test", operator="op")  # fmt: skip
    attempt(good, "stale")


def test_a_candidate_that_is_not_ready_is_rejected_not_dropped(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    _client, _stored, snap_file, export_file = campaign_ready(make_client, tmp_path, three()[:1])
    snap = json.loads(snap_file.read_text())
    snap["snapshot"]["candidates"][0]["backtest_ready"] = False  # e.g. a REFUSED inheritance
    snap["snapshot"]["candidates"][0]["open"] = ["C-16 needs evidence"]
    snap["sha256"] = campaigns.canonical_sha(snap["snapshot"])
    alt = tmp_path / "alt.json"
    alt.write_text(json.dumps(snap))
    s = RUNNER.run(
        alt, export_file, tmp_path / "out", "operator approval of the rehearsal", head=HEAD, seeds=5
    )
    assert s["statuses"] == {"evaluated": 0, "abandoned": 0, "rejected": 1}
    entry = json.loads(Path(s["bundle"]).read_text())["entries"][0]
    assert entry["status"] == "rejected" and "C-16" in entry["reason"]


# --------------------------------------------------------------------------- DSR methodology
def _reference_dsr(
    sr: float, days: int, skew: float, kurt: float, n: int, sharpes: list[float]
) -> float:
    """An independent implementation (erf-based normal CDF and inverse by bisection)."""

    def cdf(x: float) -> float:
        return 0.5 * (1 + math.erf(x / math.sqrt(2)))

    def inv(p: float) -> float:
        lo, hi = -10.0, 10.0
        for _ in range(200):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if cdf(mid) < p else (lo, mid)
        return (lo + hi) / 2

    var = statistics.variance(sharpes)
    gamma = 0.5772156649015329
    bar = (
        math.sqrt(var) * ((1 - gamma) * inv(1 - 1 / n) + gamma * inv(1 - 1 / (n * math.e)))
        if n > 1
        else 0.0
    )
    return cdf(
        (sr - bar) * math.sqrt(days - 1) / math.sqrt(1 - skew * sr + (kurt - 1) / 4 * sr * sr)
    )


def test_the_dsr_with_a_fixed_basis_matches_an_independent_reference() -> None:
    rng = random.Random(7)
    for _ in range(50):
        sharpes = [rng.gauss(0.0, 0.08) for _ in range(rng.randint(5, 60))]
        sr, days, skew, kurt = (
            rng.uniform(-0.2, 0.4),
            rng.randint(60, 400),
            rng.uniform(-1, 1),
            rng.uniform(2.5, 6),
        )
        n = len(sharpes) + rng.randint(0, 150)
        assert cr.dsr_with_basis(sr, days, skew, kurt, n, sharpes) == pytest.approx(
            _reference_dsr(sr, days, skew, kurt, n, sharpes), abs=1e-9
        )
    s = [0.05, -0.02, 0.1, 0.0, 0.03]
    assert cr.dsr_with_basis(0.15, 250, 0.0, 3.0, 165, s) < cr.dsr_with_basis(
        0.15, 250, 0.0, 3.0, 15, s
    )  # more trials, stricter
    with pytest.raises(cr.CampaignRunError, match="smaller than"):
        cr.dsr_with_basis(
            0.1, 100, 0.0, 3.0, 3, s
        )  # N can never be below the configurations evaluated


def test_campaign_dsr_does_not_depend_on_execution_order() -> None:
    def trial(sr: float) -> dict[str, Any]:
        gates = {
            "G1_expectancy": True,
            "G2_benchmark": True,
            "G3_drawdown": True,
            "G4_dsr": True,
            "G5_trades": True,
        }
        return {"runs": [{"scenario": "s", "slippage": 0.1, "gate": True, "gates": gates, "verdict": "PASS",
                          "out_of_sample": {"daily_sharpe": sr, "days": 274, "skew": 0.0, "kurtosis": 3.0}}]}  # fmt: skip

    a, b = trial(0.30), trial(0.10)
    s1 = [0.0, 0.05, 0.30, 0.10]
    s2 = list(reversed(s1))
    assert cr._campaign_dsr(a, 165, s1) == cr._campaign_dsr(a, 165, s2)
    assert (
        cr._campaign_dsr(b, 165, s1)["runs"][0]["dsr"]
        == cr._campaign_dsr(b, 165, s2)["runs"][0]["dsr"]
    )


def test_ranking_never_promotes_on_maximum_profit_alone() -> None:
    def trial(net: float, dd: float, exp: float) -> dict[str, Any]:
        return {"runs": [{"gate": True, "benchmark": {"p95": 0.0}, "out_of_sample": {
            "net": net, "max_drawdown": dd, "expectancy": exp, "profit_factor": 1.3, "trades": 200,
            "series": {"monthly_net": {"2026-01": 1.0}}}}]}  # fmt: skip

    def dsr(v: float) -> dict[str, Any]:
        return {"runs": [{"gate": True, "dsr": v}]}

    rich_lucky = cr.ranking_key(trial(9000.0, 0.09, 5.0), dsr(0.951))
    steady = cr.ranking_key(trial(1500.0, 0.04, 1.0), dsr(0.99))
    assert steady > rich_lucky  # a higher minimum DSR outranks a larger profit


def test_noise_strategies_rarely_pass_the_frozen_protocol() -> None:
    """D-5: 200 noise strategies (random rules on a random walk) through the real protocol: the
    false-PASS rate stays at or below 5 %, independently of any AI generator."""
    from maq_api.factory import engine

    from .test_factory_engine import GOLD, TestPointInTime, simple_spec

    passes = 0
    for seed in range(200):
        walk = TestPointInTime()._walk(1200, seed=seed)
        sp = protocol.split(len(walk))
        side = "buy" if seed % 2 else "sell"
        res = protocol.evaluate(simple_spec(side=side), walk[: sp.oos_end], GOLD,
                                engine.Costs(slippage=0.1, commission_per_lot=7), seeds=10)  # fmt: skip
        passes += res["verdict"] == "PASS"
    assert passes / 200 <= 0.05


def test_the_server_constants_equal_the_protocol() -> None:
    assert protocol.GATES == cr.GATES and protocol.BENCHMARK_SEEDS == cr.BENCHMARK_SEEDS

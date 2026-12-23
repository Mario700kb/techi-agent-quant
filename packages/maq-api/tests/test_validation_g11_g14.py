"""G11 / G14 (A6 section 12): the independent-validation workflow (local; NOT activated). Synthetic fixtures only:
small generated MT5 exports dated inside the proposed V windows, never market data, never the hold-out.

Activation is simulated per test with ``monkeypatch`` only (``VALIDATION_ACTIVATED`` and an eligible copy of the
span register); the shipped constants stay False / reserved and are asserted as such.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import (
    CampaignJob,
    FactoryStrategyVersion,
    Operator,
    ResearchEvidence,
    ResearchEvidenceTrade,
    ResearchJob,
    ResearchPackageIssue,
)
from maq_api.factory import native_parity, promotion
from maq_api.research import (
    datasets,
    firewall,
    qualification,
    spans,
    trial_ledger,
    windows_package,
)
from maq_api.research import validation_eligibility as ve
from maq_api.research import validation_exposure as vx
from maq_api.research import validation_protocol as vp
from maq_api.services import config_versions as cv
from maq_api.services import research_datasets
from maq_api.services import validation_authorization as authz
from maq_api.services import validation_evaluations as vals
from research_engine import runner, validator

from .test_research_engine_engine import simple_spec
from .test_research_engine_external import PROFILE_SHA, costs_v2
from .test_research_rc2_corrective import _icm

RULE = "fixed_+02"
V1_END = datetime(
    2022, 1, 14, 0, 0, tzinfo=UTC
)  # a synthetic V1 export: 2022-01-03 14:00Z .. 2022-01-13
V2_END = datetime(
    2023, 8, 14, 0, 0, tzinfo=UTC
)  # a synthetic V2 export: 2023-08-03 14:00Z .. 2023-08-13
DEV = {"trades": 300, "open_market_days": 150, "net_sd": 12.5, "evidence": []}


def _ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


def _actor(client: TestClient) -> str:
    with _ctx(client).database.session() as db:
        return str(db.scalars(select(Operator)).one().id)


def _export(end: datetime, n: int = 3000) -> bytes:
    return _icm(n=n, end=end, server="Test-Demo")


def _costs() -> dict[str, bytes]:
    return {s: costs_v2(s, rule=RULE) for s in vp.SCENARIOS}


def _strategy() -> tuple[str, dict[str, Any], bytes]:
    spec = simple_spec().model_dump(mode="json", exclude_none=True)
    return simple_spec().version_id(), spec, json.dumps(spec).encode()


def _protocol(v1: bytes, v2: bytes, *, warmup: int | None = None, seed: int = 1,
              spread: dict[str, bool] | None = None) -> dict[str, Any]:  # fmt: skip
    vid, spec, _ = _strategy()
    warmup = vp.canonical_warmup_bars(spec) if warmup is None else warmup
    costs = _costs()
    return vp.build(
        strategy_version=vid,
        parameters=spec,
        cost_profile={"key": "cp-0001", "version": 1, "sha256": PROFILE_SHA},
        costs={s: runner.sha256(b) for s, b in costs.items()},
        datasets={"V1": runner.sha256(v1), "V2": runner.sha256(v2)},
        warmup_bars=warmup,
        seed=seed,
        development=DEV,
        bar_spread_usable=ve.BAR_SPREAD_USABLE if spread is None else spread,
    )


def _deactivate(monkeypatch: pytest.MonkeyPatch) -> None:
    """The register and constants as shipped BEFORE the 2026-12-12 activation (reserved V, both flags off): the
    blocked paths stay tested exactly as before."""
    monkeypatch.setattr(spans, "SPANS", spans.RESERVED_V_SPANS)
    monkeypatch.setattr(spans, "REGISTER_SHA256", spans.register_of(spans.RESERVED_V_SPANS)["sha256"])
    monkeypatch.setattr(vp, "VALIDATION_ACTIVATED", False)
    monkeypatch.setattr(ve, "ELIGIBILITY_ACTIVATED", False)


def _activate(monkeypatch: pytest.MonkeyPatch) -> None:
    """TEST ONLY: the reviewed switch and the PREPARED stage-2 register body with its own sha256 (exactly what a
    reviewed ``V_ELIGIBLE_ACTIVATED`` commit would make active); the shipped constants never change."""
    monkeypatch.setattr(spans, "SPANS", spans.ELIGIBLE_V_SPANS)
    monkeypatch.setattr(spans, "REGISTER_SHA256", spans.register_with_v_eligible()["sha256"])
    monkeypatch.setattr(vp, "VALIDATION_ACTIVATED", True)


@pytest.fixture
def activated(monkeypatch: pytest.MonkeyPatch) -> None:
    _activate(monkeypatch)


DEV_START = datetime(2024, 2, 5, tzinfo=UTC)  # inside the development span xauusd-factory-is


def _dev_evidence(db: Any, eid: str, version: str, *, g2: bool | None = True, trades: int = 150,
                  nets: list[float] | None = None) -> None:  # fmt: skip
    """A synthetic, non-synthetic-authorized development gating record (G1/G3/G5 pass; G2 as given) with optional
    trade rows (one exit per session, so the trial accounting has a Sharpe ratio)."""
    end = DEV_START + timedelta(days=28)
    bench = None if g2 is None else {"g2_pass": g2, "p95": 10.0}
    db.add(ResearchEvidence(evidence_id=eid, format="techi-research-evidence/1", source="docker_engine",
                            duplicate_key=eid, strategy_version=version, config_sha256="0" * 64,
                            engine_kind="python", instrument="XAUUSD", timeframe="M5", dataset_sha256="1" * 64,
                            window_start=DEV_START, window_end=end, data_authorization="authorized_dev",
                            holdout_boundary=datetime(2026, 8, 10, tzinfo=UTC), trades=trades, net=300.0,
                            metrics={"expectancy": 2.0, "max_drawdown": 200.0, "benchmark": bench}, eligibility={},
                            eligibility_status="research_trial", engineering_verdict="PASS",
                            financial_verdict="positive", learning_eligible=False, manifest={},
                            job_spec_sha256=eid, engine_image="sha256:" + "e" * 64, engine_sha256="f" * 64,
                            bundle_sha256=eid[::-1], bundle_bytes=1, storage_ref=eid[:16],
                            generated_at=end))  # fmt: skip
    db.flush()
    for k, net in enumerate(nets or []):
        t = DEV_START + timedelta(days=k, hours=15)
        row = dict.fromkeys(("mfe", "mae", "spread_cost", "slippage_cost", "swap", "commission"), "")
        db.add(ResearchEvidenceTrade(evidence_id=eid, seq=k + 1, trade_id=str(k + 1), side="buy",
                                     entry_time=t.isoformat(), entry_price="2000", exit_time=(t + timedelta(hours=1))
                                     .isoformat(), exit_price=f"{2000 + net / 10:.2f}", volume="0.1", stop="1990",
                                     target="2010", entry_reason="entry_buy", exit_reason="target", gross=str(net),
                                     net=str(net), net_value=net, **row))  # fmt: skip


def _register_version(client: TestClient, vid: str, spec: dict[str, Any], source: str, *,
                      g2: bool | None = True) -> None:  # fmt: skip
    """A registered version that is a development candidate (G1, G2, G3, G5 on its development gating record); with
    ``g2`` False / None its development screen fails / is incomplete."""
    with _ctx(client).database.session() as db:
        if db.get(FactoryStrategyVersion, vid) is None:
            db.add(FactoryStrategyVersion(id=vid, strategy_id="SF-TEST", version_label=vid[:12], status="RESEARCH",
                                          engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M5", spec=spec,
                                          source_file=source))  # fmt: skip
            db.flush()
            _dev_evidence(db, f"dev-{vid[:40]}", vid, g2=g2)


def _authorize(client: TestClient, p: dict[str, Any], v1: bytes, v2: bytes, **approve: Any) -> dict[str, Any]:
    """F03: the operator path before a claim: register the two exports' manifests, assess eligibility (every overlap
    acknowledged, a covering closure calendar) and record the APPROVED authorization bound to the current inputs."""
    actor = _actor(client)
    with _ctx(client).database.session() as db:
        for data in (v1, v2):
            if research_datasets.manifest(db, research_datasets.key_for(runner.sha256(data))) is None:
                research_datasets.register(db, actor, _manifest(data))
    with _ctx(client).database.session() as db:
        manifests = {w: research_datasets.manifest(db, research_datasets.key_for(runner.sha256(d)))
                     for w, d in (("V1", v1), ("V2", v2))}  # fmt: skip
        scan = vx.scan(db)
        acks = [r["id"] for rows in scan["overlaps"].values() for r in rows]
        assessed = ve.assess(protocol=p, protocol_approval={"protocol_sha256": p["protocol_sha256"],
                             "approved_by": actor}, manifests=manifests, registered=manifests,  # type: ignore[arg-type]
                             quality={w: _quality(a, b) for w, a, b in vp.WINDOWS},
                             calendar_periods=("2022-01-01", "2024-01-01"), exposure_scan=scan, acknowledged=acks)  # fmt: skip
        assert assessed["eligible_for_operator_review"] is True, assessed["failing"]
        return authz.approve(db, actor, p, assessed, **approve)


def _unit_claim(p: dict[str, Any]) -> dict[str, Any]:
    """An in-memory claim shape for UNIT tests of the engine run only (``run_window`` records nothing; ``record_run``
    and ``decide`` re-check the authorization against the database)."""
    return {"protocol_sha256": p["protocol_sha256"], "authorization": {"consumed_version": 2, "binding_sha256": ""}}


# ---------------------------------------------------------------------------- 1. the protocol
def test_the_shipped_constants_are_the_reviewed_2026_12_12_activation() -> None:
    assert vp.VALIDATION_ACTIVATED is True and ve.ELIGIBILITY_ACTIVATED is True  # activated 2026-12-12 (reviewed)
    assert spans.V_ELIGIBLE_ACTIVATED is True and spans.SPANS == spans.ELIGIBLE_V_SPANS
    assert (
        vp.AGGREGATION_RULE["status"] == "frozen"
        and vp.activation_problem() is None
    )
    assert [s.status for s in spans.SPANS if s.span_class == "V"] == ["eligible"]
    assert spans.REGISTER_SHA256 == ELIGIBLE_REGISTER and CURRENT_REGISTER in spans.REGISTER_VERSIONS  # stage 2
    assert (
        vp.MIN_WINDOW_TRADES == 30 and qualification.G5_MIN_TRADES == 100 and vp.G4_MIN_DSR == 0.95
    )
    assert [(w, a.isoformat(), b.isoformat()) for w, a, b in vp.WINDOWS] == [
        ("V1", "2022-01-03T00:00:00+00:00", "2023-02-01T00:00:00+00:00"),
        ("V2", "2023-08-02T00:00:00+00:00", "2024-01-01T00:00:00+00:00"),
    ]


def test_the_protocol_hash_is_stable_and_its_rule_is_frozen() -> None:
    v1, v2 = _export(V1_END, 200), _export(V2_END, 200)
    a, b = _protocol(v1, v2, warmup=60), _protocol(v1, v2, warmup=60)
    assert a == b and vp.verify(a) == a["protocol_sha256"] and len(a["protocol_sha256"]) == 64
    assert a["aggregation"]["status"] == "frozen" and a["evaluation"]["concatenated"] is False
    assert [w["id"] for w in a["windows"]] == ["V1", "V2"] and a["evaluation"]["warmup_bars"] == 60
    assert _protocol(v1, v2, warmup=60, seed=2)["protocol_sha256"] != a["protocol_sha256"]
    tampered = {**a, "evaluation": {**a["evaluation"], "warmup_bars": 10}}
    with pytest.raises(vp.ProtocolError) as changed:
        vp.verify(tampered)
    assert changed.value.code == "protocol_changed"
    body = {k: v for k, v in a.items() if k != "protocol_sha256"}
    body["gates"] = {**body["gates"], "min_window_trades": 5}
    with pytest.raises(vp.ProtocolError) as rule:
        vp.verify({**body, "protocol_sha256": vp.sha256_of(body)})
    assert rule.value.code == "protocol_rule_changed"
    with pytest.raises(vp.ProtocolError) as one_file:
        _protocol(v1, v1)
    assert one_file.value.code == "windows_not_separate"
    vid, spec, _ = _strategy()
    with pytest.raises(vp.ProtocolError) as params:
        vp.build(strategy_version=vid, parameters={**spec, "version": "0.2"}, cost_profile={"key": "k", "version": 1,
                 "sha256": PROFILE_SHA}, costs=dict.fromkeys(vp.SCENARIOS, PROFILE_SHA),
                 datasets={"V1": "1" * 64, "V2": "2" * 64}, warmup_bars=10, seed=1, development=DEV,
                 bar_spread_usable=ve.BAR_SPREAD_USABLE)  # fmt: skip
    assert params.value.code == "parameters_mismatch"
    power = a["power"]
    assert power["use"].startswith("reported only") and power["trades_per_open_market_day"] == 2.0
    assert (
        power["windows"]["V1"]["expected_trades"]
        == 2.0 * power["windows"]["V1"]["open_market_days"]
        > 0
    )
    assert power["minimum_detectable_expectancy"] is not None


def test_the_minimum_detectable_expectancy_uses_a_one_sided_t() -> None:
    assert (
        round(vp.t_quantile(0.95, 1000), 3) == 1.646 and round(vp.t_quantile(0.8, 1000), 3) == 0.842
    )
    assert round(vp.t_quantile(0.95, 20), 2) == 1.72
    mde = vp.minimum_detectable_expectancy(100, 10.0)
    assert mde is not None and 2.4 < mde < 2.6 and vp.minimum_detectable_expectancy(3, 10.0) is None


# ---------------------------------------------------------------------------- 2. aggregation (pure)
def _summary(trades: int, expectancy: float = 1.0, drawdown: float = 100.0, g2: bool | None = True,
             days: dict[str, float] | None = None) -> dict[str, Any]:  # fmt: skip
    gates = qualification.gates({"trades": trades, "metrics": {"expectancy": expectancy, "max_drawdown": drawdown,
                                 "benchmark": None if g2 is None else {"g2_pass": g2}}})  # fmt: skip
    return {"trades": trades, "net": trades * expectancy, "expectancy": expectancy, "max_drawdown": drawdown,
            "net_sd": 5.0, "g2": None if g2 is None else {"g2_pass": g2, "p95": 0.0},
            "gates": {k: gates[k] for k in ("G1", "G2", "G3")}, "daily_returns": days or {}}  # fmt: skip


def _runs(**override: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for w in ("V1", "V2"):
        for s in vp.SCENARIOS:
            summary = override.get(f"{w}_{s}", _summary(60))
            status = "technical_failure" if summary.get("technical") else "complete"
            out.append({"window": w, "scenario": s, "status": status, "error": summary.get("technical"),
                        "summary": None if status != "complete" else summary})  # fmt: skip
    return out


G4_PASS = {"available": True, "dsr_n_sel": 0.97, "n_sel": 300}


def test_the_aggregation_rule_pass_fail_and_inconclusive() -> None:
    p = _protocol(_export(V1_END, 200), _export(V2_END, 200))
    ok = vp.aggregate(p, _runs(), G4_PASS)
    assert (
        ok["verdict"] == "PASS" and ok["pooled"]["trades"] == 120 and ok["pooled"]["G5"] == "pass"
    )
    assert (
        ok["power"]["use"].startswith("reported only")
        and ok["power"]["observed"]["pooled_base_trades"] == 120
    )
    # a gate failure with at least 30 trades: FAIL (combined_stress counts as much as base)
    bad = vp.aggregate(p, _runs(V2_combined_stress=_summary(40, expectancy=-0.5)), G4_PASS)
    assert bad["verdict"] == "FAIL" and bad["windows"]["V2"]["failed_gates"] == [
        "combined_stress.G1"
    ]
    dd = vp.aggregate(p, _runs(V1_base=_summary(60, drawdown=1500.0)), G4_PASS)
    assert dd["verdict"] == "FAIL" and "base.G3" in dd["windows"]["V1"]["failed_gates"]
    g2 = vp.aggregate(p, _runs(V1_base=_summary(60, g2=False)), G4_PASS)
    assert g2["verdict"] == "FAIL"
    # insufficient trades in a window: INCONCLUSIVE, even with a failing gate (never a silent pass)
    thin = vp.aggregate(p, _runs(V1_base=_summary(25, expectancy=-1.0)), G4_PASS)
    assert (
        thin["verdict"] == "INCONCLUSIVE"
        and thin["windows"]["V1"]["status"] == "insufficient_trades"
    )
    pooled = vp.aggregate(p, _runs(**{f"{w}_{s}": _summary(35) for w in ("V1", "V2") for s in vp.SCENARIOS}),
                          G4_PASS)  # fmt: skip
    assert (
        pooled["verdict"] == "INCONCLUSIVE"
        and pooled["pooled"]["trades"] == 70
        and pooled["pooled"]["G5"] == "fail"
    )
    broken = vp.aggregate(p, _runs(V2_base={"technical": "gap_open_position"}), G4_PASS)
    assert broken["verdict"] == "INCONCLUSIVE" and broken["windows"]["V2"]["status"] == "incomplete"
    assert broken["pooled"]["trades"] is None
    no_g2 = vp.aggregate(p, _runs(V1_combined_stress=_summary(60, g2=None)), G4_PASS)
    assert no_g2["verdict"] == "INCONCLUSIVE"
    assert vp.aggregate(p, _runs(), None)["verdict"] == "INCONCLUSIVE"
    assert (
        vp.aggregate(p, _runs(), {"available": False, "reason": "x"})["verdict"] == "INCONCLUSIVE"
    )
    low = vp.aggregate(p, _runs(), {"available": True, "dsr_n_sel": 0.5, "n_sel": 300})
    assert low["verdict"] == "FAIL" and low["pooled"]["G4"] == "fail"
    assert ok["rule"] == "techi-validation-aggregation/1" and ok["rule_status"] == "frozen"


def test_pooled_daily_returns_never_overlap() -> None:
    runs = _runs(
        V1_base=_summary(60, days={"2022-01-03": 0.01}),
        V2_base=_summary(60, days={"2023-08-02": -0.01}),
    )
    assert vp.pooled_returns(runs) == {date(2022, 1, 3): 0.01, date(2023, 8, 2): -0.01}
    twice = _runs(
        V1_base=_summary(60, days={"2022-01-03": 0.01}),
        V2_base=_summary(60, days={"2022-01-03": 0.0}),
    )
    with pytest.raises(vp.ProtocolError):
        vp.pooled_returns(twice)


# ---------------------------------------------------------------------------- 3. separate window runs
def test_v1_and_v2_run_separately_each_warming_up_inside_its_own_export(activated: None) -> None:
    v1, v2 = _export(V1_END), _export(V2_END)
    p = _protocol(v1, v2, warmup=60)
    _, _, raw = _strategy()
    costs = _costs()
    unit = _unit_claim(p)
    a = vals.run_window(p, "V1", "base", strategy_raw=raw, dataset_raw=v1, costs_raw=costs["base"], claim=unit)
    b = vals.run_window(p, "V2", "base", strategy_raw=raw, dataset_raw=v2, costs_raw=costs["base"], claim=unit)
    again = vals.run_window(
        p, "V1", "base", strategy_raw=raw, dataset_raw=v1, costs_raw=costs["base"], claim=unit
    )
    assert a["status"] == b["status"] == "complete"
    assert (
        again["result_sha256"] == a["result_sha256"]
    )  # no state carried from V2 (or anything) into V1
    for run, (w, lo, hi) in ((a, vp.WINDOWS[0]), (b, vp.WINDOWS[1])):
        first = spans._aware(run["bars"]["first"])
        assert (
            lo <= first and spans._aware(run["bars"]["last"]) < hi
        )  # every bar read is the window's own export
        assert run["bars"]["warmup"] == 60 and run["evaluated"]["warmup_bars"] == 60
        assert spans._aware(run["evaluated"]["start"]) == first + timedelta(minutes=5 * 60)
        assert (
            run["span"]["read"]["spans"] == ["xauusd-histdata-v-candidate"] and run["window"] == w
        )
        assert run["span"]["purpose"] == "validation" and len(run["job_spec_sha256"]) == 64
        assert run["dataset_sha256"] == runner.sha256(v1 if w == "V1" else v2)
    assert a["summary"]["trades"] > 30 and set(a["summary"]["gates"]) == {"G1", "G2", "G3"}
    assert (
        min(a["summary"]["daily_returns"]) >= "2022-01-03"
        and min(b["summary"]["daily_returns"]) >= "2023-08-02"
    )


def test_an_export_crossing_the_exclusion_or_starting_in_the_embargo_is_never_evaluated(
    activated: None,
) -> None:
    _, _, raw = _strategy()
    costs = _costs()
    crossing = _export(
        datetime(2023, 2, 1, 2, 0, tzinfo=UTC), 120
    )  # V1's last hours + the coverage exclusion
    embargo = _export(
        datetime(2022, 1, 3, 4, 0, tzinfo=UTC), 120
    )  # starts in the 2021-12-31 .. 2022-01-03 embargo
    v2 = _export(V2_END, 200)
    for v1, codes in ((crossing, {"validation_window_excluded"}),
                      (embargo, {"unclassified_refused", "validation_data_unavailable"})):  # fmt: skip
        p = _protocol(v1, v2, warmup=10)
        run = vals.run_window(
            p, "V1", "base", strategy_raw=raw, dataset_raw=v1, costs_raw=costs["base"], claim=_unit_claim(p)
        )
        assert (
            run["status"] == "technical_failure"
            and run["error"] in codes
            and run["summary"] is None
        )


def test_nothing_runs_or_is_claimed_while_validation_is_not_activated(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _deactivate(monkeypatch)  # the blocked path, as before the 2026-12-12 activation
    v1, v2 = _export(V1_END, 200), _export(V2_END, 200)
    p = _protocol(v1, v2)
    _, _, raw = _strategy()
    with pytest.raises(vals.ValidationRefused) as run:
        vals.run_window(
            p, "V1", "base", strategy_raw=raw, dataset_raw=v1, costs_raw=_costs()["base"]
        )
    assert run.value.code == "validation_not_activated"
    with _ctx(client).database.session() as db, pytest.raises(vals.ValidationRefused) as claim:
        vals.claim(db, _actor(client), p)
    assert claim.value.code == "validation_not_activated"


# ---------------------------------------------------------------------------- 4. the one-time claim and the record
def test_the_claim_is_one_time_per_version_and_protocol(
    client: TestClient, activated: None
) -> None:
    v1, v2 = _export(V1_END, 200), _export(V2_END, 200)
    p = _protocol(v1, v2)
    actor = _actor(client)
    with _ctx(client).database.session() as db, pytest.raises(vals.ValidationRefused) as unknown:
        vals.claim(db, actor, p)
    assert unknown.value.code == "unknown_strategy_version"
    vid, spec, _ = _strategy()
    _register_version(client, vid, spec, "evolution:test")
    _authorize(client, p, v1, v2)
    with _ctx(client).database.session() as db:
        before = trial_ledger.accounting(db, {}, set())
        vals.claim(db, actor, p)
    for again in (
        p,
        _protocol(v1, v2, seed=7),
        _protocol(v1, v2, warmup=30),
    ):  # the same or ANY later protocol
        with (
            _ctx(client).database.session() as db,
            pytest.raises(vals.ValidationRefused) as refused,
        ):
            vals.claim(db, actor, again)
        assert refused.value.code == "validation_already_claimed"
    with _ctx(client).database.session() as db:
        after = trial_ledger.accounting(db, {}, set())
        rows = vals.records(db, vid)
        with pytest.raises(vals.ValidationRefused) as other:
            vals.record_run(
                db, actor, vid, {"protocol_sha256": "0" * 64, "window": "V1", "scenario": "base"}
            )
    assert other.value.code == "protocol_mismatch"
    assert [r["record"] for r in rows] == ["claim"] and rows[0]["validation"][
        "protocol_sha256"
    ] == p["protocol_sha256"]
    # a claim without runs is one selection unit and (conservatively) one execution
    assert (
        before["components"]["validation_looks"] == 0
        and before["selection"]["validation_looks"] == 0
    )
    assert after["n_sel"] == before["n_sel"] + 1 and after["n_raw"] == before["n_raw"] + 1
    assert (
        after["components"]["validation_looks"] == 1
        and after["components"]["validation_executions"] == 1
    )


def test_the_whole_evaluation_records_claim_runs_and_a_final_verdict(
    client: TestClient, activated: None
) -> None:
    v1, v2 = _export(V1_END), _export(V2_END)
    p = _protocol(v1, v2, warmup=60)
    vid, spec, raw = _strategy()
    _register_version(client, vid, spec, "evolution:test")
    actor = _actor(client)
    _authorize(client, p, v1, v2)
    with _ctx(client).database.session() as db:
        before = trial_ledger.accounting(db, {}, set())
    out = vals.evaluate(_ctx(client).database, p, strategy_raw=raw, datasets={"V1": v1, "V2": v2}, costs=_costs(),
                        actor=actor)  # fmt: skip
    with _ctx(client).database.session() as db:
        rows = vals.records(db, vid)
        after = trial_ledger.accounting(db, {}, set())
        verdict = vals.verdict_of(db, vid)
        assert vals.passed(db, vid) is False
        with pytest.raises(promotion.PromotionError) as refused:
            promotion._require_validation(db, vid)
        with pytest.raises(vals.ValidationRefused) as final:
            vals.decide(db, actor, vid)
    assert [r["record"] for r in rows] == ["claim"] + ["window_run"] * 4 + ["verdict"]
    assert {(r["validation"]["window"], r["validation"]["scenario"]) for r in rows[1:5]} == {
        (w, s) for w, _, _ in vp.WINDOWS for s in vp.SCENARIOS}  # fmt: skip
    assert all(r["validation"]["status"] == "complete" and len(r["validation"]["result_sha256"]) == 64
               for r in rows[1:5])  # fmt: skip
    # the synthetic random walk loses money with hundreds of trades: FAIL (a gate failed with >= 30 trades)
    assert out["verdict"] == verdict["verdict"] == "FAIL"  # type: ignore[index]
    assert out["trial_accounting"]["n_sel_includes_this_look"] is True
    assert [x["result_sha256"] for x in out["runs"]] == [
        r["validation"]["result_sha256"] for r in rows[1:5]
    ]
    assert after["n_sel"] == before["n_sel"] + 1 and after["n_raw"] == before["n_raw"] + 4
    assert (
        refused.value.code == "validation_missing"
        and final.value.code == "validation_already_decided"
    )
    with _ctx(
        client
    ).database.session() as db:  # nothing became research evidence (never learning input)
        found = db.scalars(select(ResearchEvidence)).all()
        assert [e.evidence_id for e in found] == [f"dev-{vid[:40]}"]  # only the development record it needed
        assert all(not spans.validation_spans_touched(e.window_start, e.window_end) for e in found)


def test_insufficient_trades_give_an_inconclusive_verdict(
    client: TestClient, activated: None
) -> None:
    v1, v2 = _export(V1_END, 120), _export(V2_END, 120)
    p = _protocol(v1, v2, warmup=80)
    vid, spec, raw = _strategy()
    _register_version(client, vid, spec, "evolution:test")
    _authorize(client, p, v1, v2)
    out = vals.evaluate(_ctx(client).database, p, strategy_raw=raw, datasets={"V1": v1, "V2": v2}, costs=_costs(),
                        actor=_actor(client))  # fmt: skip
    agg = out["aggregation"]
    assert out["verdict"] == "INCONCLUSIVE"
    assert {agg["windows"][w]["status"] for w in ("V1", "V2")} == {"insufficient_trades"}
    assert any("< 30" in r for r in agg["inconclusive_reasons"]) and agg["pooled"]["G5"] == "fail"


def test_validation_records_never_pass_the_generator_firewall(
    client: TestClient, activated: None
) -> None:
    assert {"validation", "verdict", "gates", "dsr"} <= firewall.FORBIDDEN_KEYS
    v1, v2 = _export(V1_END, 200), _export(V2_END, 200)
    p = _protocol(v1, v2)
    vid, spec, _ = _strategy()
    _register_version(client, vid, spec, "x.yaml")
    _authorize(client, p, v1, v2)
    with _ctx(client).database.session() as db:
        vals.claim(db, _actor(client), p)
        content = cv.get_version(db, vals.KIND, vals.key_for(vid), 1).content
    for payload in ({"validation": {"window": "V1"}}, {"context": content}, {"x": [content]}):
        with pytest.raises(firewall.FirewallRefused) as refused:
            firewall.check(payload, "generator")
        assert refused.value.code == "forbidden_key"
    verdict = {"x": {"verdict": "PASS", "aggregation": {"pooled": {"G4": "pass"}}}}
    with pytest.raises(firewall.FirewallRefused):
        firewall.check(verdict, "hypothesis_generation")


def test_promotion_accepts_only_an_aggregated_pass(client: TestClient, activated: None,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.services import research_validations

    actor = _actor(client)
    v1, v2 = _export(V1_END, 200), _export(V2_END, 200)
    versions = {}
    for verdict, side in (("PASS", "buy"), ("FAIL", "sell"), ("INCONCLUSIVE", None)):
        spec_model = simple_spec(side=side) if side else simple_spec(cooldown_bars=1)
        spec = spec_model.model_dump(mode="json", exclude_none=True)
        vid = spec_model.version_id()
        p = vp.build(strategy_version=vid, parameters=spec, cost_profile={"key": "cp-0001", "version": 1,
                     "sha256": PROFILE_SHA}, costs={s: runner.sha256(b) for s, b in _costs().items()},
                     datasets={"V1": runner.sha256(v1), "V2": runner.sha256(v2)}, warmup_bars=vp.canonical_warmup_bars(spec), seed=1,
                     development=DEV, bar_spread_usable=ve.BAR_SPREAD_USABLE)  # fmt: skip
        _register_version(client, vid, spec, "evolution:test")
        _authorize(client, p, v1, v2)
        with _ctx(client).database.session() as db:
            with pytest.raises(promotion.PromotionError) as before:
                promotion._require_validation(db, vid)
            assert before.value.code == "validation_missing"
            vals.claim(db, actor, p)
            vals.record_verdict(db, actor, vid, {"strategy_version": vid, "protocol_sha256": p["protocol_sha256"],
                                                 "verdict": verdict})  # fmt: skip
        versions[verdict] = vid
    # a reproduction verdict of the OD-09 validator never counts, whatever it says
    monkeypatch.setattr(
        research_validations,
        "latest",
        lambda _db: {
            "e": {"purpose": "validation", "verdict": "pass"},
            "f": {"purpose": "validation", "verdict": "reproduced"},
        },
    )
    with _ctx(client).database.session() as db:
        promotion._require_validation(db, versions["PASS"])  # accepted
        for verdict in ("FAIL", "INCONCLUSIVE"):
            with pytest.raises(promotion.PromotionError) as refused:
                promotion._require_validation(db, versions[verdict])
            assert refused.value.code == "validation_missing"


# ---------------------------------------------------------------------------- 5. G14 warm-up and exposure
def test_a_new_read_range_warming_up_inside_v_or_the_embargo_is_refused() -> None:
    t = spans._aware
    assert vx.read_range_problem(t("2023-11-20T00:00"), t("2024-03-01T00:00"),
                                 window_start=t("2024-01-02T00:00"))[0] == "warmup_in_validation_span"  # type: ignore[index]  # fmt: skip
    assert (
        vx.read_range_problem(t("2021-12-31T06:00"), t("2021-12-31T12:00"))[0]
        == "validation_span_refused"
    )  # type: ignore[index]
    assert (
        vx.read_range_problem(t("2023-12-01T00:00"), t("2023-12-20T00:00"))[0]
        == "validation_span_refused"
    )  # type: ignore[index]
    assert (
        vx.read_range_problem(
            t("2024-01-09T00:00"), t("2024-03-01T00:00"), window_start=t("2024-01-10")
        )
        is None
    )
    assert vx.read_range_problem(t("2021-06-01T00:00"), t("2021-12-30T00:00")) is None  # D only
    # native parity: an H1 native IS export warming up from 2023-11-20 (server) is refused before any comparison
    win = native_parity.Window(is_end=10, first_utc=t("2024-01-02T01:00"), is_last_utc=t("2024-03-01T00:00"),
                               oos_from_utc=t("2024-05-01T00:00"))  # fmt: skip
    native = SimpleNamespace(
        time=[datetime(2023, 11, 20), datetime(2024, 2, 1)], timeframe_minutes=60
    )
    with pytest.raises(native_parity.ParityRefused) as refused:
        native_parity.check_read_range(SimpleNamespace(), native, "gmt2_gmt3_us_dst", win)  # type: ignore[arg-type]
    assert refused.value.code == "warmup_in_validation_span" and isinstance(
        refused.value, native_parity.ParityError
    )
    clean = SimpleNamespace(
        time=[datetime(2024, 1, 10), datetime(2024, 2, 1)], timeframe_minutes=60
    )
    native_parity.check_read_range(SimpleNamespace(), clean, "gmt2_gmt3_us_dst", win)  # type: ignore[arg-type]
    # a tester package whose EA warm-up margin reaches V names the warm-up
    problem = windows_package.tester_span_problem(date(2024, 1, 3), date(2024, 3, 1))
    assert (
        problem is not None
        and problem.startswith("warmup_in_validation_span")
        and "span register" in problem
    )
    assert windows_package.tester_span_problem(date(2024, 1, 9), date(2024, 3, 1)) is None


def _evidence(db: Any, eid: str, start: datetime, *, learning: bool, job_sha: str | None = None,
              source: str = "docker_engine", manifest: dict[str, Any] | None = None) -> None:  # fmt: skip
    if source == "mt5_native_tester":
        db.add(ResearchPackageIssue(package_id="p-" + eid, nonce="n-" + eid, package_sha256="3" * 64,
                                    manifest_sha256="4" * 64, revision=1, ex5_sha256="2" * 64,
                                    holdout_boundary=datetime(2026, 8, 10, tzinfo=UTC), manifest={},
                                    created_at=start))  # fmt: skip
        db.flush()
    db.add(ResearchEvidence(evidence_id=eid, format="techi-research-evidence/1", source=source, duplicate_key=eid,
                            strategy_version="9" * 64, config_sha256="0" * 64, engine_kind="python",
                            instrument="XAUUSD", timeframe="M5", dataset_sha256="1" * 64, window_start=start,
                            window_end=start + timedelta(days=20), data_authorization="authorized_dev",
                            holdout_boundary=datetime(2026, 8, 10, tzinfo=UTC), trades=40, net=1.0, metrics={},
                            eligibility={}, eligibility_status="research_trial", engineering_verdict="PASS",
                            financial_verdict="positive", learning_eligible=learning, manifest=manifest or {},
                            job_spec_sha256=job_sha or eid, engine_image="sha256:" + "e" * 64, engine_sha256="f" * 64,
                            **({"package_id": "p-" + eid, "nonce": "n-" + eid, "ex5_sha256": "2" * 64,
                                "terminal_build": 5000} if source == "mt5_native_tester" else {}),
                            bundle_sha256=eid[::-1], bundle_bytes=1, storage_ref=eid[:16], generated_at=start))  # fmt: skip


def _job(db: Any, jid: str, kind: str, start: str, end: str, **spec: Any) -> None:
    body = {
        "format": "techi-research-job/1",
        "kind": kind,
        "window": {"start": start, "end": end},
        **spec,
    }
    result = spec.pop("_result", None)
    db.add(ResearchJob(id=jid, kind=kind, spec={k: v for k, v in body.items() if k != "_result"},
                       spec_sha256=jid.ljust(64, "0"), state="succeeded", attempts=1, result=result,
                       created_at=datetime(2026, 12, 1, tzinfo=UTC)))  # fmt: skip


def test_the_exposure_scan_classifies_every_overlap_with_v1_and_v2(client: TestClient) -> None:
    with _ctx(client).database.session() as db:
        empty = vx.scan(db)
        # a development job whose recorded warm-up starts inside V2, a selection look, an optimization search, a
        # robustness job, a learning-eligible record, a native tester run with an EA warm-up in V2
        _job(
            db,
            "j-dev",
            "backtest",
            "2024-01-05T00:00:00Z",
            "2024-02-01T00:00:00Z",
            _result={"bars": {"first": "2023-12-28T00:00:00Z"}},
        )
        _job(
            db,
            "j-sel",
            "screen",
            "2022-03-01T00:00:00Z",
            "2022-04-01T00:00:00Z",
            purpose="selection",
        )
        _job(
            db, "j-opt", "screen", "2022-05-01T00:00:00Z", "2022-06-01T00:00:00Z", purpose="search"
        )
        _job(db, "j-rob", "backtest", "2023-09-01T00:00:00Z", "2023-10-01T00:00:00Z")
        db.flush()
        db.add(
            CampaignJob(
                campaign_key="rc-x", job_id="j-rob", role="robustness", recorded_by="backfill"
            )
        )
        _evidence(db, "e-learn", datetime(2022, 7, 1, tzinfo=UTC), learning=True)
        _evidence(
            db,
            "e-native",
            datetime(2024, 1, 3, tzinfo=UTC),
            learning=False,
            source="mt5_native_tester",
            manifest={"run": {"first_m1_bar_utc": "2023-12-27T00:00:00Z"}},
        )
        found = vx.scan(db)
        db.rollback()
    assert empty["format"] == "techi-validation-exposure/1"
    assert {r["id"] for r in empty["overlaps"]["V2"]} == {"native_warmup:native-is-warmup-h1",
                                                          "native_warmup:native-is-warmup-m15",
                                                          "native_warmup:native-is-warmup-m5"}  # fmt: skip
    assert (
        empty["overlaps"]["V1"] == []
        and empty["decision_without_acknowledgement"]["V1"]["eligible"] is True
    )
    kinds = {w: {r["id"]: r["kind"] for r in rows} for w, rows in found["overlaps"].items()}
    assert kinds["V1"] == {"selection:j-sel": "selection", "optimization:j-opt": "optimization",
                           "learning:e-learn": "learning"}  # fmt: skip
    assert kinds["V2"]["development_backtest:j-dev"] == "development_backtest"
    assert kinds["V2"]["robustness:j-rob"] == "robustness"
    assert kinds["V2"]["native_warmup:e-native:warmup"] == "native_warmup"
    decision = vx.decide(
        found["overlaps"], acknowledged=[i for i in kinds["V2"] if i.startswith("native_warmup")]
    )
    assert decision["V1"]["eligible"] is False and "learning:e-learn" in decision["V1"]["blocking"]
    assert decision["V2"]["eligible"] is False and decision["V2"]["unacknowledged"] == []
    # native warm-up / integrity reads are never silently ignored: eligible only once acknowledged
    only = {"V1": [], "V2": list(empty["overlaps"]["V2"])}
    assert (
        vx.decide(only)["V2"]["eligible"] is False
        and len(vx.decide(only)["V2"]["unacknowledged"]) == 3
    )
    assert vx.decide(only, [r["id"] for r in only["V2"]])["V2"]["eligible"] is True


# ---------------------------------------------------------------------------- 6. the eligibility assessment
def _manifest(data: bytes) -> dict[str, Any]:
    return datasets.build(
        data, source="synthetic export", provenance="test fixture", timezone_rule=RULE
    )


def _quality(start: datetime, end: datetime) -> dict[str, Any]:
    months = ve._months(start, end)
    return {"coverage": {"rule": "techi-coverage/1", "monthly_outage_hours": dict.fromkeys(months, 2.0)},
            "missing_bar_intervals": [], "no_tick_intervals": [], "partial_buckets": 0,
            "timestamp_rule_verified": True, "dst_rule_verified": True, "calendar_covers_window": True}  # fmt: skip


def test_the_eligibility_assessment_never_activates_and_lists_failing_criteria(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _deactivate(monkeypatch)  # the blocked path, as before the 2026-12-12 activation
    v1, v2 = _export(V1_END, 200), _export(V2_END, 200)
    p = _protocol(v1, v2)
    manifests = {"V1": _manifest(v1), "V2": _manifest(v2)}
    actor = _actor(client)
    with _ctx(client).database.session() as db:
        for m in manifests.values():
            research_datasets.register(db, actor, m)
        stored = {w: research_datasets.manifest(db, research_datasets.key_for(m["sha256"]))
                  for w, m in manifests.items()}  # fmt: skip
        scan = vx.scan(db)
    quality = {w: _quality(a, b) for w, a, b in vp.WINDOWS}
    register_before = spans.register()
    # an explicit calendar that does not cover V (independent of the shipped holidays.COVERS, which may grow)
    today = ve.assess(protocol=p, protocol_approval=None, manifests=manifests, registered=stored, quality=quality,
                      calendar_periods=("2024-01-01", "2025-12-31"), exposure_scan=scan)  # fmt: skip
    assert today["activated"] is False and today["changes_span_register"] is False
    assert today["span"] == {"id": "xauusd-histdata-v-candidate", "status": "reserved"}
    assert today["eligible_for_operator_review"] is False
    failing = set(today["failing"])
    # no 2022-2023 closure calendar, no protocol approval, integrity reads and native warm-up unacknowledged
    assert {"V1.calendar_covers_window", "V2.calendar_covers_window", "protocol_frozen_and_approved",
            "V1.exposure_clean_or_acknowledged", "V2.exposure_clean_or_acknowledged"} <= failing  # fmt: skip
    for w in ("V1", "V2"):
        c = today["criteria"]["windows"][w]
        assert all(c[k]["pass"] for k in ("provenance_verified", "hashes_immutable", "coverage_acceptable",
                                          "timestamps_verified", "warmup_safe"))  # fmt: skip
    acks = [r["id"] for rows in scan["overlaps"].values() for r in rows]
    assert acks and all(
        r["kind"] in vx.ACKNOWLEDGE for rows in scan["overlaps"].values() for r in rows
    )
    covers = ("2022-01-01", "2024-01-01")
    ready = ve.assess(protocol=p, protocol_approval={"protocol_sha256": p["protocol_sha256"], "approved_by": "op"},
                      manifests=manifests, registered=stored, quality=quality, calendar_periods=covers,
                      exposure_scan=scan, acknowledged=acks)  # fmt: skip
    assert ready["failing"] == [] and ready["eligible_for_operator_review"] is True
    assert ready["activated"] is False and ready["span"]["status"] == "reserved"
    assert spans.register() == register_before and spans.REGISTER_SHA256.startswith("bc61da42")
    # a month over the techi-coverage/1 limit, a changed manifest, a too-early export
    worse = {**quality, "V2": {**quality["V2"], "coverage": {"rule": "techi-coverage/1",
             "monthly_outage_hours": {**quality["V2"]["coverage"]["monthly_outage_hours"], "2023-10": 30.5}}}}  # fmt: skip
    changed = {**manifests, "V1": {**manifests["V1"], "rows": 1}}
    bad = ve.assess(protocol=p, protocol_approval={"protocol_sha256": p["protocol_sha256"], "approved_by": "op"},
                    manifests=changed, registered=stored, quality=worse, calendar_periods=covers,
                    exposure_scan=scan, acknowledged=acks)  # fmt: skip
    assert {"V2.coverage_acceptable", "V1.hashes_immutable"} <= set(bad["failing"])
    assert bad["eligible_for_operator_review"] is False


def test_the_warm_up_is_never_below_the_engines_canonical_one_and_is_recorded() -> None:
    v1, v2 = b"v1", b"v2"
    _, spec, _ = _strategy()
    canonical = vp.canonical_warmup_bars(spec)
    assert canonical >= 1
    frozen = _protocol(v1, v2)  # the canonical value is the default and is recorded with the protocol
    assert frozen["evaluation"]["warmup_canonical_bars"] == canonical
    if canonical > 1:
        with pytest.raises(vp.ProtocolError) as below:
            _protocol(v1, v2, warmup=canonical - 1)
        assert below.value.code == "warmup_below_canonical"



# ---------------------------------------------------------------------------- 7. pooled G4 series (task 1)
def test_the_pooled_g4_series_holds_observed_trading_days_only_and_never_fills_the_exclusion() -> None:
    from maq_markets import sessions

    (_, v1_start, v1_end), (_, v2_start, v2_end) = vp.WINDOWS
    v1_trades = [{"exit": "2022-01-03T15:00:00Z", "net": 10.0},
                 {"exit": "2023-01-31T23:30:00Z", "net": 5.0}]  # after the 2023-01-31 close  # fmt: skip
    v2_trades = [{"exit": "2023-08-02T10:00:00Z", "net": -4.0}, {"exit": "2023-12-29T20:00:00Z", "net": 6.0}]
    a = vp.window_daily_returns(v1_trades, first_bar=v1_start, window_end=v1_end)
    b = vp.window_daily_returns(v2_trades, first_bar=v2_start, window_end=v2_end)
    assert (min(a), max(a), len(a)) == (date(2022, 1, 3), date(2023, 1, 31), 282)
    assert (min(b), max(b), len(b)) == (date(2023, 8, 2), date(2023, 12, 29), 108)
    assert a[date(2023, 1, 31)] == pytest.approx(5.0 / 10_010.0)  # the late exit is realized in the last session
    runs = [{"window": w, "scenario": "base", "status": "complete",
             "summary": {"daily_returns": {d.isoformat(): v for d, v in r.items()}}}
            for w, r in (("V1", a), ("V2", b))]  # fmt: skip
    pooled = vp.pooled_returns(runs)
    excluded = sessions.sessions_between(date(2023, 2, 1), date(2023, 8, 1))
    assert len(excluded) == 130 and not set(excluded) & set(pooled)  # the exclusion contributes NO observation
    assert len(pooled) == 282 + 108 and date(2024, 1, 1) not in pooled
    stats = trial_ledger.sharpe_stats(pooled)
    assert stats is not None and stats["days"] == 390  # the DSR's T is the number of observed sessions
    # the shared development helper (unchanged, G4 elsewhere) would have filled the partly excluded 2023-02-01
    assert date(2023, 2, 1) in trial_ledger.daily_returns(v1_trades, window=(v1_start, v1_end))
    for day in ("2023-02-01", "2023-05-15", "2024-01-01"):  # a session of the exclusion or after V2: refused
        w = "V2" if day == "2024-01-01" else "V1"
        bad = [{"window": w, "scenario": "base", "status": "complete", "summary": {"daily_returns": {day: 0.0}}}]
        with pytest.raises(vp.ProtocolError) as refused:
            vp.pooled_returns(bad)
        assert refused.value.code == "session_outside_window"
    # the verdict reports the observations it pooled
    p = _protocol(_export(V1_END, 200), _export(V2_END, 200))
    days = {"V1_base": _summary(60, days={"2022-01-03": 0.01, "2022-01-04": 0.0}),
            "V2_base": _summary(60, days={"2023-08-02": -0.01})}  # fmt: skip
    obs = vp.aggregate(p, _runs(**days), G4_PASS)["pooled"]["daily_observations"]
    assert obs == {"V1": 2, "V2": 1, "total": 3, "rule": "techi-validation-pooling/1"}
    assert p["evaluation"]["pooling"] == vp.POOLING_RULE


# ---------------------------------------------------------------------------- 8. G2 bypass (task 2)
def test_only_a_development_candidate_can_claim_g2_failing_or_missing_evidence_is_refused(
    client: TestClient, activated: None
) -> None:
    v1, v2 = _export(V1_END, 200), _export(V2_END, 200)
    actor = _actor(client)
    cases = {"fail": (simple_spec(cooldown_bars=2), False), "incomplete": (simple_spec(cooldown_bars=3), None),
             "no_evidence": (simple_spec(cooldown_bars=4), True)}  # fmt: skip
    for status, (model, g2) in cases.items():
        spec, vid = model.model_dump(mode="json", exclude_none=True), model.version_id()
        if status == "no_evidence":
            with _ctx(client).database.session() as db:
                db.add(FactoryStrategyVersion(id=vid, strategy_id="SF-TEST", version_label=vid[:12],
                                              status="RESEARCH", engine="agent_quant_mt5", instrument="XAUUSD",
                                              timeframe="M5", spec=spec, source_file="evolution:test"))  # fmt: skip
        else:
            _register_version(client, vid, spec, "evolution:test", g2=g2)
        p = vp.build(strategy_version=vid, parameters=spec, cost_profile={"key": "cp-0001", "version": 1,
                     "sha256": PROFILE_SHA}, costs={s: runner.sha256(b) for s, b in _costs().items()},
                     datasets={"V1": runner.sha256(v1), "V2": runner.sha256(v2)},
                     warmup_bars=vp.canonical_warmup_bars(spec), seed=1, development=DEV,
                     bar_spread_usable=ve.BAR_SPREAD_USABLE)  # fmt: skip
        with _ctx(client).database.session() as db:
            assert vals.development_candidate(db, vid)["status"] == status
            with pytest.raises(vals.ValidationRefused) as refused:
                vals.claim(db, actor, p)
        assert refused.value.code == "not_development_candidate" and status in str(refused.value)
        with _ctx(client).database.session() as db:  # nothing recorded, no look counted
            assert vals.records(db, vid) == []
            assert trial_ledger.accounting(db, {}, set())["components"]["validation_looks"] == 0
    # the same version with G2 passing is a candidate and claims
    vid, spec, _ = _strategy()
    _register_version(client, vid, spec, "evolution:test")
    _authorize(client, _protocol(v1, v2), v1, v2)
    with _ctx(client).database.session() as db:
        found = vals.development_candidate(db, vid)
        row = vals.claim(db, actor, _protocol(v1, v2))
    assert found["status"] == "pass" and found["stage"] == "development_candidate" and row["version"] == 1


# ---------------------------------------------------------------------------- 9. bar-spread usability (task 3)
def test_a_bar_spread_reader_is_refused_while_a_window_has_no_usable_bar_spread() -> None:
    from maq_api.factory.spec import StrategySpec

    assert ve.BAR_SPREAD_USABLE == {"V1": False, "V2": True}  # reviewed dataset facts (V1 degenerate zero spread)
    body = simple_spec().model_dump(mode="json", exclude_none=True)
    stats = {"history": "trailing_bar_spreads", "trailing_days": 28, "live": "latest_representative_profile"}
    body = {**body, "filters": {"spread_gate": "above_hour_p95"},
            "costs": {**body.get("costs", {}), "spread_statistics": stats}}  # fmt: skip
    gate = StrategySpec.model_validate(body)
    spec = gate.model_dump(mode="json", exclude_none=True)
    assert gate.bar_spread_readers() == ["filters.spread_gate"]
    kw = {"strategy_version": gate.version_id(), "parameters": spec, "seed": 1, "development": DEV,
          "cost_profile": {"key": "cp-0001", "version": 1, "sha256": PROFILE_SHA},
          "costs": dict.fromkeys(vp.SCENARIOS, PROFILE_SHA), "datasets": {"V1": "1" * 64, "V2": "2" * 64},
          "warmup_bars": vp.canonical_warmup_bars(spec)}  # fmt: skip
    with pytest.raises(vp.ProtocolError) as refused:
        vp.build(**kw, bar_spread_usable=ve.BAR_SPREAD_USABLE)
    assert refused.value.code == "bar_spread_not_usable" and "V1" in str(refused.value)
    for flags in ({"V1": True}, {"V1": "yes", "V2": True}, None):
        with pytest.raises(vp.ProtocolError) as bad:
            vp.build(**kw, bar_spread_usable=flags)  # type: ignore[arg-type]
        assert bad.value.code == "invalid_protocol"
    usable = vp.build(**kw, bar_spread_usable={"V1": True, "V2": True})
    assert usable["evaluation"]["bar_spread_usable"] == {"V1": True, "V2": True}
    assert usable["evaluation"]["bar_spread_readers"] == ["filters.spread_gate"]
    # a hand-edited body with the reviewed flags and a recomputed sha256 is refused by verify as well
    forged = {k: v for k, v in usable.items() if k != "protocol_sha256"}
    forged["evaluation"] = {**forged["evaluation"], "bar_spread_usable": dict(ve.BAR_SPREAD_USABLE)}
    with pytest.raises(vp.ProtocolError) as verify:
        vp.verify({**forged, "protocol_sha256": vp.sha256_of(forged)})
    assert verify.value.code == "bar_spread_not_usable"
    # a specification without bar-spread elements runs on both windows; the flags are frozen in the body
    plain = _protocol(b"v1", b"v2")
    assert plain["evaluation"]["bar_spread_usable"] == {"V1": False, "V2": True}
    assert plain["evaluation"]["bar_spread_readers"] == []
    # the eligibility assessment requires the protocol to carry exactly the reviewed facts
    wrong = _protocol(b"v1", b"v2", spread={"V1": True, "V2": True})
    for protocol, want in ((plain, True), (wrong, False)):
        out = ve.assess(protocol=protocol, protocol_approval=None, manifests={}, registered={}, quality={},
                        calendar_periods=(), exposure_scan={})  # fmt: skip
        assert out["criteria"]["windows"]["V1"]["bar_spread_flags_reviewed"]["pass"] is want
        assert out["criteria"]["windows"]["V2"]["bar_spread_flags_reviewed"]["pass"] is True
        assert out["bar_spread"]["usable"] == {"V1": False, "V2": True}


# ---------------------------------------------------------------------------- 10. stage-2 reproduction plan (task 4)
CURRENT_REGISTER = "bc61da428a3c4643e924f6235301c62b6cfb30bb54b2c67109023f15ed4c1159"
ELIGIBLE_REGISTER = "74811b4a5e18e0e4e576a923165e1891c86d37567ffbabed5a1a38ff9c4d8c88"
DEVELOPMENT_2010_REGISTER = "5da764a103f4404788fced9d5a01769db682ae2216df8d09ca8dacf8cb35f837"  # OD-DATA-4, prepared


def test_the_register_versions_are_pinned_and_differ_only_in_the_v_status(monkeypatch: pytest.MonkeyPatch) -> None:
    _deactivate(monkeypatch)  # the pre-activation register is the recorded one
    assert spans.REGISTER_SHA256 == CURRENT_REGISTER == spans.register()["sha256"]
    prepared = spans.register_with_v_eligible()
    assert prepared["sha256"] == ELIGIBLE_REGISTER
    assert set(spans.REGISTER_VERSIONS) == {CURRENT_REGISTER, ELIGIBLE_REGISTER, DEVELOPMENT_2010_REGISTER}
    assert spans.REGISTER_VERSIONS[CURRENT_REGISTER].spans == spans.RESERVED_V_SPANS
    current = spans.register()
    assert [s["id"] for s in prepared["spans"]] == [s["id"] for s in current["spans"]]
    changed = [(a["id"], a["status"], b["status"]) for a, b in zip(current["spans"], prepared["spans"], strict=True)
               if a != b]  # fmt: skip
    assert changed == [("xauusd-histdata-v-candidate", "reserved", "eligible")]
    assert prepared["validation_spans"] == ["xauusd-histdata-v-candidate"]
    assert "xauusd-histdata-v-candidate" not in prepared["reserved_spans"]
    assert {k: v for k, v in prepared.items() if k not in ("spans", "validation_spans", "reserved_spans", "sha256")} \
        == {k: v for k, v in current.items() if k not in ("spans", "validation_spans", "reserved_spans", "sha256")}  # fmt: skip
    with pytest.raises(spans.SpanRefused) as unknown, spans.recorded_register("0" * 64):
        pass
    assert unknown.value.code == "register_version_unknown"
    with spans.recorded_register(ELIGIBLE_REGISTER):
        assert spans.active_register_sha256() == ELIGIBLE_REGISTER
        assert spans.classify("2022-02-01", "2022-03-01")["register_sha256"] == ELIGIBLE_REGISTER
    assert spans.active_register_sha256() == CURRENT_REGISTER  # context-local, never a global switch


def test_evidence_recorded_under_the_current_register_reproduces_after_activation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _deactivate(monkeypatch)  # recorded before the 2026-12-12 activation
    from . import test_research_engine_external as ext

    i = ext.job_for(ext.thirdparty_bytes(ext.START), ext.costs_v2())
    recorded = ext.run(i)  # a development evidence result of today
    assert {recorded["span"][k]["register_sha256"] for k in ("dataset", "read")} == {CURRENT_REGISTER}

    def files(result: dict[str, Any]) -> dict[str, bytes]:
        return {"job.json": runner.canonical(i["job"]), "strategy.json": i["strategy"], "dataset.csv": i["dataset"],
                "costs.json": i["costs"],
                "expected.json": runner.canonical({"result": result, "result_sha256": runner.result_sha256(result)})}  # fmt: skip

    _activate(monkeypatch)  # the reviewed stage-2 change: the prepared eligible body becomes the active register
    assert spans.REGISTER_SHA256 == spans.active_register_sha256() == ELIGIBLE_REGISTER
    rerun = ext.run(i)  # without the reproduction plan the same job now hashes differently
    assert runner.result_sha256(rerun) != runner.result_sha256(recorded)
    assert rerun["span"]["read"]["register_sha256"] == ELIGIBLE_REGISTER
    out = validator.validate(files(recorded), apply_limits=False)
    assert out["verdict"] == "reproduced", out["detail"]
    assert out["span_register"] == {"recorded": CURRENT_REGISTER, "current": ELIGIBLE_REGISTER}
    assert out["span"]["register_sha256"] == CURRENT_REGISTER
    assert validator.validate(files(rerun), apply_limits=False)["verdict"] == "reproduced"  # new evidence: no pin
    assert "span_register" not in validator.validate(files(rerun), apply_limits=False)
    forged = json.loads(runner.canonical(recorded))
    for k in ("dataset", "read"):
        forged["span"][k]["register_sha256"] = "0" * 64
    refused = validator.validate(files(forged), apply_limits=False)
    assert refused["verdict"] == "refused" and refused["detail"] == "register_version_unknown"
    assert spans.active_register_sha256() == ELIGIBLE_REGISTER  # nothing stays pinned


# ---------------------------------------------------------------------------- 11. synthetic end-to-end (task 5)
def _patterned(end: datetime, n: int = 3000) -> bytes:
    """A synthetic export with a deterministic momentum pattern (each M5 step continues the previous one's sign by
    1.5 on top of uniform noise): a close-above-open BUY has an edge that random entries do not. Never market data."""
    import random

    rng = random.Random(5)
    out, close, step = [], 2000.0, 1.0
    for line in _export(end, n).decode().splitlines():
        if line and line[0].isdigit():
            f = line.split(",")
            step = rng.uniform(-2, 2) + (1.5 if step > 0 else -1.5)
            o, c = close, round(close + step, 2)
            f[1:5] = [f"{o:.2f}", f"{max(o, c) + rng.uniform(0, 1):.2f}", f"{min(o, c) - rng.uniform(0, 1):.2f}",
                      f"{c:.2f}"]  # fmt: skip
            close, line = c, ",".join(f)
        out.append(line)
    return ("\n".join(out) + "\n").encode()


def test_synthetic_end_to_end_acceptance_of_the_validation_chain(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert vp.VALIDATION_ACTIVATED is True and ve.ELIGIBILITY_ACTIVATED is True  # shipped: activated 2026-12-12
    v1, v2 = _patterned(V1_END), _patterned(V2_END)
    model = simple_spec(risk_per_trade=0.002)
    spec, vid = model.model_dump(mode="json", exclude_none=True), model.version_id()
    raw = json.dumps(spec).encode()
    actor = _actor(client)
    with _ctx(client).database.session() as db:  # a development candidate (G1, G2, G3, G5) + one other research unit
        db.add(FactoryStrategyVersion(id=vid, strategy_id="SF-TEST", version_label=vid[:12], status="RESEARCH",
                                      engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M5", spec=spec,
                                      source_file="evolution:e2e"))  # fmt: skip
        db.flush()
        _dev_evidence(db, "dev-e2e", vid, nets=[5.0, -3.0, 8.0, 2.0, -1.0, 6.0, 4.0, -2.0, 7.0, 3.0])
        _dev_evidence(db, "dev-other", "8" * 64, nets=[1.0, -2.0, 3.0, -1.0, 2.0, 0.5, -0.5, 1.5])
    costs = _costs()
    # 1. the frozen protocol (reviewed bar-spread facts), 2. the eligibility assessment
    p = vp.build(strategy_version=vid, parameters=spec, cost_profile={"key": "cp-0001", "version": 1,
                 "sha256": PROFILE_SHA}, costs={s: runner.sha256(b) for s, b in costs.items()},
                 datasets={"V1": runner.sha256(v1), "V2": runner.sha256(v2)},
                 warmup_bars=vp.canonical_warmup_bars(spec), seed=1, development=DEV,
                 bar_spread_usable=ve.BAR_SPREAD_USABLE)  # fmt: skip
    manifests = {"V1": _manifest(v1), "V2": _manifest(v2)}
    with _ctx(client).database.session() as db:
        for m in manifests.values():
            research_datasets.register(db, actor, m)
        stored = {w: research_datasets.manifest(db, research_datasets.key_for(m["sha256"]))
                  for w, m in manifests.items()}  # fmt: skip
        scan = vx.scan(db)
    acks = [r["id"] for rows in scan["overlaps"].values() for r in rows]
    # TEST ONLY activation: the prepared eligible register and both reviewed switches
    _activate(monkeypatch)
    monkeypatch.setattr(ve, "ELIGIBILITY_ACTIVATED", True)
    assessed = ve.assess(protocol=p, protocol_approval={"protocol_sha256": p["protocol_sha256"], "approved_by": "op"},
                         manifests=manifests, registered=stored, quality={w: _quality(a, b) for w, a, b in vp.WINDOWS},
                         calendar_periods=("2022-01-01", "2024-01-01"), exposure_scan=scan, acknowledged=acks)  # fmt: skip
    assert assessed["failing"] == [] and assessed["eligible_for_operator_review"] is True
    assert assessed["activated"] is True and assessed["span"]["status"] == "eligible"
    assert assessed["register_sha256"] == p["evaluation_register_sha256"] == ELIGIBLE_REGISTER
    with _ctx(client).database.session() as db, pytest.raises(promotion.PromotionError) as early:
        promotion._require_validation(db, vid)
    assert early.value.code == "validation_missing"
    # 2b. F03: the operator's APPROVED decision on this assessment, bound to the current inputs
    with _ctx(client).database.session() as db:
        scan = vx.scan(db)
    acks = [r["id"] for rows in scan["overlaps"].values() for r in rows]
    assessed = ve.assess(protocol=p, protocol_approval={"protocol_sha256": p["protocol_sha256"], "approved_by": "op"},
                         manifests=manifests, registered=stored, quality={w: _quality(a, b) for w, a, b in vp.WINDOWS},
                         calendar_periods=("2022-01-01", "2024-01-01"), exposure_scan=scan, acknowledged=acks)  # fmt: skip
    with _ctx(client).database.session() as db:
        approval = authz.approve(db, actor, p, assessed)
    assert approval["content"]["validation"]["binding"]["eligibility"]["sha256"] == authz.assessment_sha256(assessed)
    with _ctx(client).database.session() as db:
        before = trial_ledger.accounting(db, {}, set())
    # 3. one-time claim, 4. V1 and V2 runs (separately, both scenarios), 5. the aggregated verdict
    out = vals.evaluate(_ctx(client).database, p, strategy_raw=raw, datasets={"V1": v1, "V2": v2}, costs=costs,
                        actor=actor)  # fmt: skip
    agg = out["aggregation"]
    assert out["verdict"] == "PASS", (agg["fail_reasons"], agg["inconclusive_reasons"])
    assert agg["pooled"]["G5"] == agg["pooled"]["G4"] == "pass" and agg["pooled"]["trades"] >= 100
    obs = agg["pooled"]["daily_observations"]
    assert obs["total"] == obs["V1"] + obs["V2"] == agg["pooled"]["dsr"]["days"] > 0
    # 6. the trial accounting counts the look (N_sel + 1, every window run in N_raw)
    with _ctx(client).database.session() as db:
        after = trial_ledger.accounting(db, {}, set())
        rows = vals.records(db, vid)
        promotion._require_validation(db, vid)  # 7. promotion accepts the aggregated PASS
        assert vals.passed(db, vid) is True
    assert after["n_sel"] == before["n_sel"] + 1 and after["n_raw"] == before["n_raw"] + 4
    assert after["components"]["validation_looks"] == 1 and out["trial_accounting"]["n_sel_includes_this_look"]
    assert [r["record"] for r in rows] == ["claim"] + ["window_run"] * 4 + ["verdict"]
    assert rows[0]["validation"]["development"]["status"] == "pass"
    assert {r["validation"]["span"]["read"]["register_sha256"] for r in rows[1:5]} == {ELIGIBLE_REGISTER}
    # 8. a second claim is refused (the same protocol or any other)
    for again in (p, {**p, "evaluation": {**p["evaluation"], "seed": 2}}):
        body = {k: v for k, v in again.items() if k != "protocol_sha256"}
        with _ctx(client).database.session() as db, pytest.raises(vals.ValidationRefused) as twice:
            vals.claim(db, actor, {**body, "protocol_sha256": vp.sha256_of(body)})
        assert twice.value.code == "validation_already_claimed"

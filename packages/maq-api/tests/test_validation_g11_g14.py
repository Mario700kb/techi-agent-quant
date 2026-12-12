"""G11 / G14 (A6 section 12): the independent-validation workflow (local; NOT activated). Synthetic fixtures only:
small generated MT5 exports dated inside the proposed V windows, never market data, never the hold-out.

Activation is simulated per test with ``monkeypatch`` only (``VALIDATION_ACTIVATED`` and an eligible copy of the
span register); the shipped constants stay False / reserved and are asserted as such.
"""

from __future__ import annotations

import dataclasses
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
from maq_api.services import validation_evaluations as vals
from research_engine import holidays, runner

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


def _protocol(v1: bytes, v2: bytes, *, warmup: int | None = None, seed: int = 1) -> dict[str, Any]:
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
    )


@pytest.fixture
def activated(monkeypatch: pytest.MonkeyPatch) -> None:
    """TEST ONLY: the reviewed switch and an eligible copy of the span register (the shipped ones never change)."""
    eligible = tuple(
        dataclasses.replace(s, status="eligible") if s.span_class == "V" else s for s in spans.SPANS
    )
    monkeypatch.setattr(spans, "SPANS", eligible)
    monkeypatch.setattr(vp, "VALIDATION_ACTIVATED", True)


def _register_version(client: TestClient, vid: str, spec: dict[str, Any], source: str) -> None:
    with _ctx(client).database.session() as db:
        if db.get(FactoryStrategyVersion, vid) is None:
            db.add(FactoryStrategyVersion(id=vid, strategy_id="SF-TEST", version_label=vid[:12], status="RESEARCH",
                                          engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M5", spec=spec,
                                          source_file=source))  # fmt: skip


# ---------------------------------------------------------------------------- 1. the protocol
def test_the_shipped_constants_keep_validation_blocked() -> None:
    assert vp.VALIDATION_ACTIVATED is False and ve.ELIGIBILITY_ACTIVATED is False
    assert (
        vp.AGGREGATION_RULE["status"] == "proposed"
        and vp.activation_problem() == "validation_not_activated"
    )
    assert [s.status for s in spans.SPANS if s.span_class == "V"] == ["reserved"]
    assert spans.REGISTER_SHA256.startswith("bc61da42")  # the register body is unchanged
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
    assert a["aggregation"]["status"] == "proposed" and a["evaluation"]["concatenated"] is False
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
                 datasets={"V1": "1" * 64, "V2": "2" * 64}, warmup_bars=10, seed=1, development=DEV)  # fmt: skip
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
    assert ok["rule"] == "techi-validation-aggregation/1" and ok["rule_status"] == "proposed"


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
    a = vals.run_window(p, "V1", "base", strategy_raw=raw, dataset_raw=v1, costs_raw=costs["base"])
    b = vals.run_window(p, "V2", "base", strategy_raw=raw, dataset_raw=v2, costs_raw=costs["base"])
    again = vals.run_window(
        p, "V1", "base", strategy_raw=raw, dataset_raw=v1, costs_raw=costs["base"]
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
            p, "V1", "base", strategy_raw=raw, dataset_raw=v1, costs_raw=costs["base"]
        )
        assert (
            run["status"] == "technical_failure"
            and run["error"] in codes
            and run["summary"] is None
        )


def test_nothing_runs_or_is_claimed_while_validation_is_not_activated(client: TestClient) -> None:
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
        assert db.scalars(select(ResearchEvidence)).first() is None


def test_insufficient_trades_give_an_inconclusive_verdict(
    client: TestClient, activated: None
) -> None:
    v1, v2 = _export(V1_END, 120), _export(V2_END, 120)
    p = _protocol(v1, v2, warmup=80)
    vid, spec, raw = _strategy()
    _register_version(client, vid, spec, "evolution:test")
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
                     development=DEV)  # fmt: skip
        _register_version(client, vid, spec, "evolution:test")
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
    client: TestClient,
) -> None:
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
    today = ve.assess(protocol=p, protocol_approval=None, manifests=manifests, registered=stored, quality=quality,
                      calendar_periods=holidays.COVERS, exposure_scan=scan)  # fmt: skip
    assert today["activated"] is False and today["changes_span_register"] is False
    assert today["span"] == {"id": "xauusd-histdata-v-candidate", "status": "reserved"}
    assert today["eligible_for_operator_review"] is False
    failing = set(today["failing"])
    # no documented 2022-2023 closure calendar, no protocol approval, integrity reads and native warm-up unacknowledged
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


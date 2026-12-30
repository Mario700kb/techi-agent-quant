"""A5 Research Learning Engine: diagnostics, comparison and hypotheses (SYNTHETIC fixtures only; no broker, no AI)."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.research import diagnostics, evidence
from maq_api.research.diagnostics import DiagnosticsError
from research_engine import runner
from tests.auth_support import PASSWORD, fresh_code

from .test_research_engine_runner import inputs
from .test_research_evidence import AT, IMAGE

API = "/api/v1/research"
STRATEGY = "a" * 64


def trade(n: int, *, side: str = "buy", day: int = 1, month: int = 7, net: float = 10.0, gross: float | None = None,
          stop: float | None = 99.0, mfe: float | None = None, mae: float | None = None) -> dict[str, Any]:  # fmt: skip
    gross = net + 1.0 if gross is None else gross
    move = (
        1.0 if gross >= 0 else -1.0
    )  # one price unit in the gross direction: value per price = |gross|
    entry = 100.0
    exit_ = entry + move if side == "buy" else entry - move
    return {"trade_id": n, "side": side, "entry_time": f"2025-{month:02d}-{day:02d}T08:00:00+00:00",
            "entry_price": entry, "exit_time": f"2025-{month:02d}-{day:02d}T09:30:00+00:00", "exit_price": exit_,
            "volume": 0.1, "stop": stop if side == "buy" or stop is None else 101.0, "target": "",
            "entry_reason": "s01", "exit_reason": "target" if net > 0 else "stop", "gross": gross,
            "commission": -0.5, "swap": 0.0, "spread_cost": -0.3, "slippage_cost": -0.2, "net": net,
            "mfe": "" if mfe is None else mfe, "mae": "" if mae is None else mae}  # fmt: skip


def record(source: str = "mt5_native_tester", **change: Any) -> dict[str, Any]:
    return {"evidence_id": "e" * 64, "source": source, "strategy_version": STRATEGY, "instrument": "XAUUSD",
            "timeframe": "M5", "dataset_sha256": "d" * 64, "window_start": "2025-07-01T00:00:00+00:00",
            "window_end": "2025-08-01T00:00:00+00:00", "data_authorization": "authorized_dev",
            "engineering_verdict": "PASS", "financial_verdict": "positive", "learning_eligible": True,
            "eligibility": {"limitations": []}, **change}  # fmt: skip


def rows(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    return evidence.read_trades(evidence.trades_csv(items))


# ---------------------------------------------------------------------------- diagnostics
def test_diagnostics_are_deterministic_and_derived_only_from_the_trades() -> None:
    items = [
        trade(i, day=1 + i % 20, net=10.0 if i % 3 else -6.0, mfe=1.5, mae=0.5) for i in range(40)
    ]
    first = diagnostics.build(record(), rows(items))
    again = diagnostics.build(
        record(), rows(list(reversed(items)))
    )  # order of the CSV rows does not matter
    assert first["diagnostics_id"] == again["diagnostics_id"]
    s = first["summary"]
    assert s["trades"] == 40 and s["net"] == round(sum(t["net"] for t in items), 6)
    assert first["r"]["trades_with_r"] == 40  # stop 1 price unit away, value per price = |gross|
    assert first["excursions"]["granularity"] == "mt5_tester_deals"
    assert first["acceptance"] == {"engineering": "PASS", "financial_result": "positive", "learning_eligible": True,
                                   "qualification": "not_qualified", "promotion_eligible": False}  # fmt: skip
    assert set(first["sessions"]) <= {
        "asia",
        "asia_london",
        "london",
        "london_new_york",
        "new_york",
        "off_hours",
    }
    assert "never a qualification" in first["notice"]


def test_missing_evidence_is_reported_as_unavailable_never_estimated() -> None:
    items = [trade(i, day=1 + i, stop=None) for i in range(5)]
    limits = {"limitations": ["costs_in_fill_prices: spread and slippage are inside the fills, not itemized",
                              "no_mfe_mae: the engine does not record excursions"]}  # fmt: skip
    d = diagnostics.build(record("docker_engine", eligibility=limits), rows(items))
    assert d["excursions"] is None and "no_mfe_mae" in d["unavailable"]["excursions"]
    assert d["r"]["trades_with_r"] == 0 and d["r"]["mean"] is None and "r" in d["unavailable"]
    assert d["costs"]["cost_share_of_gross_profit"] is None and d["costs"]["in_fill_prices"] is True


def test_failure_reasons_come_from_the_closed_taxonomy_with_their_thresholds() -> None:
    items = [
        trade(i, day=1 + i, net=-2.0, gross=1.0) for i in range(10)
    ]  # positive before costs, not after
    tags = {t["code"]: t for t in diagnostics.build(record(), rows(items))["failure_reasons"]}
    assert set(tags) >= {"too_few_trades", "cost_dominated", "side_imbalance"}
    assert tags["too_few_trades"]["threshold"] == diagnostics.THRESHOLDS["too_few_trades"]
    losing = [trade(i, day=1 + i % 25, net=-5.0, gross=-4.0) for i in range(35)]
    codes = {t["code"] for t in diagnostics.build(record(), rows(losing))["failure_reasons"]}
    assert "no_pre_cost_edge" in codes and "cost_dominated" not in codes
    concentrated = [trade(1, month=7, net=100.0)] + [
        trade(i, month=8, day=1 + i % 28, net=1.0) for i in range(2, 40)
    ]
    codes = {t["code"] for t in diagnostics.build(record(), rows(concentrated))["failure_reasons"]}
    assert "regime_concentrated" in codes
    reversals = [
        trade(i, day=1 + i % 25, mfe=0.01, mae=0.4, net=-1.0, gross=-0.5) for i in range(35)
    ]
    codes = {t["code"] for t in diagnostics.build(record(), rows(reversals))["failure_reasons"]}
    assert "late_entry" in codes


def test_the_protected_window_is_refused() -> None:
    late = {
        **trade(1),
        "entry_time": "2026-08-10T00:00:00+00:00",
        "exit_time": "2026-08-10T01:00:00+00:00",
    }
    with pytest.raises(DiagnosticsError) as refused:
        diagnostics.build(record(), rows([trade(2), late]))
    assert refused.value.code == "protected_window"


def test_comparison_never_pools_sources_and_never_ranks() -> None:
    docker = diagnostics.build(
        record("docker_engine", evidence_id="1" * 64), rows([trade(1), trade(2, day=2)])
    )
    native = diagnostics.build(record(evidence_id="2" * 64), rows([trade(3, net=-3.0)]))
    out = diagnostics.compare([docker, native])
    [strategy] = out["strategies"]
    assert set(strategy["by_source"]) == {"docker_engine", "mt5_native_tester"}
    assert out["sources_never_pooled"] is True and out["ranking"] is None


# ---------------------------------------------------------------------------- routes and hypotheses
def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def bundle(authorization: str) -> bytes:
    i = inputs(simple=True)
    result = runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"])
    output = {"result": result, "result_sha256": runner.result_sha256(result)}
    return evidence.build_docker_bundle(i["job"], output, image=IMAGE, instrument="XAUUSD", timeframe="M5",
                                        authorization=authorization, generated_at=AT)  # fmt: skip


@pytest.fixture
def lab(make_client: Any, tmp_path: Path) -> TestClient:
    client: TestClient = make_client(research_evidence_dir=tmp_path / "store")
    return client


def imported(lab: TestClient, authorization: str) -> dict[str, Any]:
    body = {
        "filename": "b.zip",
        "content_b64": base64.b64encode(bundle(authorization)).decode(),
        **reauth(lab),
    }
    response = lab.post(f"{API}/evidence/import", json=body)
    assert response.status_code in (200, 201), response.text
    return dict(lab.get(f"{API}/evidence/{response.json()['evidence_id']}").json())


def test_diagnostics_and_learning_routes_read_the_stored_evidence(lab: TestClient) -> None:
    ev = imported(lab, "synthetic")
    d = lab.get(f"{API}/evidence/{ev['evidence_id']}/diagnostics")
    assert d.status_code == 200, d.text
    body = d.json()
    assert (
        body["format"] == "techi-strategy-diagnostics/1"
        and body["evidence_id"] == ev["evidence_id"]
    )
    assert body["acceptance"]["qualification"] == "not_qualified" and body["excursions"] is None
    assert lab.get(f"{API}/evidence/{'f' * 64}/diagnostics").status_code == 404
    learning = lab.get(f"{API}/learning").json()
    assert learning["comparison"]["sources_never_pooled"] is True and learning["refused"] == []
    assert "A6" in learning["blocked"]["validation_data"]  # OD-18 decided: no V span until A6


def test_hypotheses_need_eligible_evidence_and_follow_their_edges(lab: TestClient) -> None:
    synthetic = imported(lab, "synthetic")
    strategy = synthetic["strategy_version"]
    body = {"title": "Asia breakouts fail", "mechanism": "thin liquidity reverses early breakouts",
            "prediction": {"metric": "sessions.asia.expectancy", "direction": "at_most", "size": 0},
            "falsification": "a positive Asia expectancy over at least 100 trades", "applies_to": [strategy],
            "source": "operator"}  # fmt: skip
    created = lab.post(f"{API}/hypotheses", json={**body, **reauth(lab)})
    assert created.status_code == 201, created.text
    key = created.json()["key"]
    assert created.json()["content"]["status"] == "proposed"
    # a jump past under_test is refused; synthetic evidence never supports anything
    skip = {"status": "supported", "reason": "looks right", "evidence_refs": [synthetic["evidence_id"]],
            "base_version": 1}  # fmt: skip
    assert lab.post(f"{API}/hypotheses/{key}/status", json={**skip, **reauth(lab)}).json()["error"] == (
        "invalid_transition")  # fmt: skip
    test = lab.post(f"{API}/hypotheses/{key}/status", json={"status": "under_test", "reason": "queued for D runs",
                                                             "base_version": 1, **reauth(lab)})  # fmt: skip
    assert test.status_code == 201 and test.json()["version"] == 2
    fake = lab.post(
        f"{API}/hypotheses/{key}/status", json={**skip, "base_version": 2, **reauth(lab)}
    )
    assert fake.status_code == 422 and "learning-eligible" in fake.json()["message"]
    no_evidence = lab.post(f"{API}/hypotheses/{key}/status",
                           json={**skip, "evidence_refs": [], "base_version": 2, **reauth(lab)})  # fmt: skip
    assert no_evidence.status_code == 422 and no_evidence.json()["field"] == "evidence_refs"
    stale = lab.post(f"{API}/hypotheses/{key}/status",
                     json={"status": "retired", "reason": "superseded", "base_version": 1, **reauth(lab)})  # fmt: skip
    assert stale.status_code == 409  # optimistic concurrency: the history is never overwritten
    detail = lab.get(f"{API}/hypotheses/{key}").json()
    assert [v["version"] for v in detail["history"]] == [2, 1]
    assert "never a qualification" in detail["hypothesis"]["content"]["qualification"]
    listed = lab.get(f"{API}/learning").json()["hypotheses"]
    assert [h["key"] for h in listed] == [key] and listed[0]["content"]["status"] == "under_test"


def test_an_older_idea_cannot_take_a_version_that_has_its_result(lab: TestClient) -> None:
    strategy = imported(lab, "synthetic")["strategy_version"]
    body = {"title": "idea first", "mechanism": "m", "prediction": {"metric": "summary.expectancy", "direction": "at_least", "size": 0.1}, "falsification": "f", "source": "operator"}
    key = lab.post(f"{API}/hypotheses", json={**body, **reauth(lab)}).json()["key"]
    late = lab.post(f"{API}/hypotheses/{key}/status", json={"status": "under_test", "reason": "it passed", "base_version": 1, "applies_to": [strategy], **reauth(lab)})
    assert late.status_code == 422 and "already has a result" in late.json()["message"] and late.json()["field"] == "applies_to"
    study = {"criteria": "at least 0.1 R", "trial_budget": 1}
    named = lab.post(f"{API}/hypotheses", json={**body, "study": study, "applies_to": [strategy], **reauth(lab)})
    assert named.status_code == 422 and "criteria are written before a test" in named.json()["message"]
    assert lab.post(f"{API}/hypotheses", json={**body, "study": study, "applies_to": ["a" * 64], **reauth(lab)}).status_code == 201


def test_a_hypothesis_holds_no_secret_and_no_unknown_field(lab: TestClient) -> None:
    body = {"title": "x", "mechanism": "y", "prediction": {"metric": "summary.net", "direction": "increase",
            "size": 1}, "falsification": "z", "applies_to": [STRATEGY], "source": "operator", "api_key": "sk-1"}  # fmt: skip
    assert lab.post(f"{API}/hypotheses", json={**body, **reauth(lab)}).status_code == 422
    bad_source = {**body, "source": "ai_diagnosis"}
    bad_source.pop("api_key")
    response = lab.post(f"{API}/hypotheses", json={**bad_source, **reauth(lab)})
    assert response.status_code == 422 and response.json()["field"] == "source"


def test_native_tester_evidence_with_mt5_direction_codes_is_diagnosed() -> None:
    """Production 2026-12-02 (v03.8.0-rc1 acceptance): native evidence stores the side as 1 / -1 and was refused."""
    native = [
        {**trade(1), "side": "1", "entry_time": "2025-07-02T08:22:00Z", "exit_time": "2025-07-02T08:24:08Z", "mfe": "", "mae": ""},
        {**trade(2, side="sell"), "side": "-1", "entry_time": "2025-07-08T11:37:00Z", "exit_time": "2025-07-08T11:40:14Z",
         "mfe": "", "mae": ""},
    ]  # fmt: skip
    d = diagnostics.build(record(), rows(native))
    assert d["summary"]["trades"] == 2 and set(d["sides"]) == {"buy", "sell"}
    assert d["excursions"] is None and "excursions" in d["unavailable"]


@pytest.mark.parametrize(("value", "expected"), [
    ("1", "buy"), ("+1", "buy"), ("-1", "sell"),  # research EA `dir`: +1 buy, -1 sell (ScalpTypes.mqh direction)
    ("buy", "buy"), ("sell", "sell"), ("BUY", "buy"), ("SELL", "sell"), ("long", "buy"), ("short", "sell"), (" -1 ", "sell"),
])  # fmt: skip
def test_every_supported_direction_maps_to_the_evidence_contract(value: str, expected: str) -> None:
    d = diagnostics.build(record(), rows([{**trade(1), "side": value}]))
    assert set(d["sides"]) == {expected}


@pytest.mark.parametrize("value", ["0", "2", "", "up", "-", "1.0", "buy/sell"])
def test_an_unknown_direction_is_refused_never_guessed(value: str) -> None:
    with pytest.raises(DiagnosticsError) as refused:
        diagnostics.build(record(), rows([{**trade(1), "side": value}]))
    assert refused.value.code == "invalid_trade"


def test_diagnostics_never_modify_the_evidence() -> None:
    import copy

    items = rows([trade(i, day=1 + i) for i in range(5)])
    before = copy.deepcopy(items)
    rec = record()
    rec_before = copy.deepcopy(rec)
    diagnostics.build(rec, items)
    assert items == before and rec == rec_before


def test_the_diagnostics_route_leaves_the_stored_trades_untouched(lab: TestClient) -> None:
    from sqlalchemy import select

    from maq_api.db.models import ResearchEvidence, ResearchEvidenceTrade

    ev = imported(lab, "synthetic")
    ctx = lab.app.state.context  # type: ignore[attr-defined]

    def snapshot() -> list[tuple[Any, ...]]:
        with ctx.database.session() as db:
            row = db.get(ResearchEvidence, ev["evidence_id"])
            trades = db.scalars(
                select(ResearchEvidenceTrade).where(
                    ResearchEvidenceTrade.evidence_id == ev["evidence_id"]
                )
            )
            return [(row.metrics, row.manifest)] + [
                tuple(getattr(t, c) for c in evidence.TRADE_COLUMNS) for t in trades
            ]  # type: ignore[union-attr]

    before = snapshot()
    assert lab.get(f"{API}/evidence/{ev['evidence_id']}/diagnostics").status_code == 200
    assert lab.get(f"{API}/learning").status_code == 200
    assert snapshot() == before


# ---------------------------------------------------------------------------- P1-04 execution cost breakdown
def _engine_run(scenario: str) -> tuple[dict[str, Any], bytes]:
    from . import test_research_engine_external as ext

    dataset = ext.thirdparty_bytes(ext.START)
    return ext.run(ext.job_for(dataset, ext.costs_v2(scenario))), dataset


@pytest.mark.parametrize("scenario", ["base", "combined_stress"])
def test_the_cost_breakdown_reproduces_the_engine_fills(scenario: str) -> None:
    """The derived spread and slippage match the research engine's own fills (engine untouched, identity unchanged)."""
    from maq_api.factory import mt5_export
    from maq_api.factory.market_research import session_bucket

    from . import test_research_engine_external as ext

    engine_sha = runner.engine_source_sha256()
    out, dataset = _engine_run(scenario)
    trades = out["trade_list"]
    assumption = diagnostics.cost_assumption(ext.PROFILE, out["costs"]["scenario"], ext.CONTRACT["point"],
                                             reference={"cost_profile": "cp-0001"})  # fmt: skip
    found = diagnostics.cost_breakdown(trades, assumption)
    assert found["status"] == "consistent" and found["fill_check"]["mismatched"] == 0
    assert found["fill_check"]["checked"] >= 20 and found["trades_without_value"] == 0
    totals = found["totals"]
    assert (
        "identity_residual" not in found
    )  # QA: a self-referential identity is not reported as a check
    assert (
        totals["spread_cost"] > 0
        and totals["slippage_cost"] > 0
        and totals["commission"] is not None
    )
    assert found["value_per_lot"]["from_trade_move"] + found["value_per_lot"][
        "inferred_record_median"
    ] == len(trades)
    # independent check of the spread: a BUY entry fill = bar open + session spread + slippage
    bars = {b.time: b for b in runner.third_party_bars(
        mt5_export.parse(dataset, formats=(mt5_export.FORMAT, mt5_export.FORMAT_THIRD_PARTY)))}  # fmt: skip
    buys = [t for t in trades if t["side"] == "buy"]
    assert buys
    for t in buys:
        entry = diagnostics._time(t["entry_time"])
        assert entry is not None
        paid = t["entry_price"] - bars[entry].open
        expected = assumption["spread_by_session"][session_bucket(entry)] + assumption["slippage"]
        assert abs(paid - expected) <= 1e-6
    assert (
        runner.engine_source_sha256() == engine_sha
    )  # read only: the engine identity never changes


def test_the_cost_breakdown_charges_one_spread_per_trade_and_no_target_slippage() -> None:
    assumption = {"reference": {}, "point": 0.01, "scenario": {"id": "base"}, "slippage": 0.05,
                  "spread_by_session": dict.fromkeys(("asia", "asia_london", "london", "london_new_york",
                                                       "new_york", "off_hours"), 0.2)}  # fmt: skip
    # SELL stopped out: exit = stop + slippage; one spread (at the exit), two slipped fills; value 100 per price x 0.1
    sell = {"trade_id": 1, "side": "sell", "entry_time": "2024-03-06T09:00:00+00:00", "entry_price": 2000.0,
            "exit_time": "2024-03-06T10:00:00+00:00", "exit_price": 2002.05, "volume": 0.1, "stop": 2002.0,
            "target": 1990.0, "exit_reason": "stop", "gross": -20.5, "commission": 0.7, "swap": 0.0}  # fmt: skip
    # BUY at its target: one spread (at the entry), one slipped fill only
    buy = {**sell, "trade_id": 2, "side": "buy", "exit_price": 2001.0, "stop": 1990.0, "target": 2001.0,
           "exit_reason": "target", "gross": 10.0}  # fmt: skip
    found = diagnostics.cost_breakdown([sell, buy], assumption)
    assert found["status"] == "consistent" and found["fill_check"] == {**found["fill_check"], "checked": 2,
                                                                       "mismatched": 0}  # fmt: skip
    assert found["by_side"]["sell"]["spread_cost"] == pytest.approx(0.2 * 10)
    assert found["by_side"]["sell"]["slippage_cost"] == pytest.approx(0.05 * 2 * 10)
    assert found["by_side"]["buy"]["slippage_cost"] == pytest.approx(0.05 * 10)
    assert found["totals"]["gross_before_execution"] == pytest.approx(
        -20.5 + 10.0 + 2 * 2.0 + 1.0 + 0.5
    )
    # a fill the cost model does not reproduce withholds every total (never estimated)
    wrong = diagnostics.cost_breakdown([{**sell, "exit_price": 2002.10}], assumption)
    assert wrong["status"] == "inconsistent" and wrong["totals"] is None
    with pytest.raises(DiagnosticsError, match="protected_window"):
        diagnostics.cost_breakdown([{**sell, "exit_time": "2026-08-10T00:00:00+00:00"}], assumption)
    # a trade without a price move is valued with the record's median value per lot and counted as INFERRED
    flat = {**buy, "trade_id": 3, "exit_price": 2000.0, "gross": 0.0, "exit_reason": "time"}
    found = diagnostics.cost_breakdown([sell, buy, flat], assumption)
    assert found["value_per_lot"] == {
        **found["value_per_lot"],
        "from_trade_move": 2,
        "inferred_record_median": 1,
    }
    # a missing commission is never counted as zero: every figure that needs it stays unavailable
    found = diagnostics.cost_breakdown([sell, {**buy, "commission": ""}], assumption)
    assert found["totals"]["commission"] is None and found["totals"]["execution_cost_share"] is None
    assert (
        found["totals"]["execution_cost_per_trade"] is None and found["totals"]["spread_cost"] > 0
    )


def test_a_cost_assumption_never_estimates_a_missing_value() -> None:
    from . import test_research_engine_external as ext

    gap = {
        **ext.PROFILE,
        "spread_by_session": {**ext.PROFILE["spread_by_session"], "asia": {"value": None}},
    }
    with pytest.raises(DiagnosticsError, match="cost_model_unavailable"):
        diagnostics.cost_assumption(gap, {"spread_multiplier": 1}, 0.01, reference={})
    with pytest.raises(DiagnosticsError, match="cost_model_unavailable"):
        diagnostics.cost_assumption(ext.PROFILE, {"spread_multiplier": 0.5}, 0.01, reference={})
    ok = diagnostics.cost_assumption(ext.PROFILE, {"id": "combined_stress", "spread_multiplier": 2.0,
                                                   "slippage_add_points": 1.0}, 0.01, reference={})  # fmt: skip
    assert ok["slippage"] == pytest.approx(0.06) and ok["spread_by_session"][
        "asia"
    ] == pytest.approx(0.70)


def test_the_learning_monitor_adds_costs_attribution_and_weaknesses_on_read(
    lab: TestClient,
) -> None:
    ev = imported(lab, "synthetic")
    dev = lab.get(f"{API}/learning").json()["development"]
    record = next(r for r in dev["records"] if r["evidence_id"] == ev["evidence_id"])
    # no recorded techi-research-costs/2 run behind this costs/1 bundle: unavailable, never estimated
    assert record["costs"]["status"] == "unavailable" and "totals" not in record["costs"]
    assert (
        dev["attribution"]["format"] == "techi-lesson-attribution/1"
        and dev["attribution"]["requests"] == []
    )
    assert dev["weaknesses"]["format"] == "techi-learning-weaknesses/1"
    assert "never a gate" in dev["weaknesses"]["notice"]
    assert record["market"]["format"] == "techi-market-adjusted/1" and "limitations" not in record["market"]
    # synthetic evidence is never eligible: shown per record, never counted in the summary
    assert dev["market_adjusted"]["timeframes"] == {} and dev["market_adjusted"]["generator_visible"] is False
    assert (
        dev["cross_timeframe"]["sent"] is False
        and dev["cross_timeframe"]["firewall"]["generator_facing"] is True
    )


def test_the_learning_monitor_derives_consistent_costs_from_the_recorded_cost_model(
    lab: TestClient,
) -> None:
    """HTTP positive path: recorded costs/2 run summary -> registered cost profile (sha256) -> dataset point ->
    consistent per-record totals (synthetic fixtures; the evidence is never modified)."""
    from maq_api.db.models import ResearchEvidence, ResearchJob
    from maq_api.services import config_versions as cv
    from maq_api.services import research_costs, research_datasets

    from . import test_research_engine_external as ext

    out, dataset = _engine_run("base")
    i = ext.job_for(dataset, ext.costs_v2("base"))
    output = {"result": out, "result_sha256": runner.result_sha256(out)}
    data = evidence.build_docker_bundle(i["job"], output, image=IMAGE, instrument="XAUUSD", timeframe="M5",
                                        authorization="synthetic", generated_at=AT)  # fmt: skip
    body = {"filename": "c.zip", "content_b64": base64.b64encode(data).decode(), **reauth(lab)}
    response = lab.post(f"{API}/evidence/import", json=body)
    assert response.status_code in (200, 201), response.text
    eid = response.json()["evidence_id"]
    ctx = lab.app.state.context  # type: ignore[attr-defined]
    with ctx.database.session() as db:
        row = db.get(ResearchEvidence, eid)
        assert row is not None and row.cost_model_sha256 == out["costs"]["sha256"]
        profile = cv.propose(db, None, research_costs.KIND, "cp-0001", ext.PROFILE, system=True)
        assert profile.content_sha256 == ext.PROFILE_SHA == out["costs"]["cost_profile"]["sha256"]
        cv.propose(db, None, research_datasets.KIND, research_datasets.key_for(row.dataset_sha256),
                   {"format": "techi-dataset/1", "sha256": row.dataset_sha256,
                    "classification": {"operator_decision_required": True},
                    "symbol_spec_at_export": {"point": "0.01"}}, system=True)  # fmt: skip
        db.add(ResearchJob(kind="backtest", spec=i["job"], spec_sha256=str(row.job_spec_sha256), state="succeeded",
                           result=out))  # fmt: skip
        db.commit()
    dev = lab.get(f"{API}/learning").json()["development"]
    costs = next(r for r in dev["records"] if r["evidence_id"] == eid)["costs"]
    assert costs["status"] == "consistent" and costs["fill_check"]["mismatched"] == 0
    assert costs["fill_check"]["checked"] > 0 and costs["totals"]["trades"] == len(
        out["trade_list"]
    )
    assert costs["totals"]["spread_cost"] > 0 and costs["totals"]["gross"] == pytest.approx(
        sum(t["gross"] for t in out["trade_list"]), abs=1e-6
    )
    assert dev["limits"] == {"max_records": 1000, "records_total": 1, "truncated": False}


def test_stress_pairs_follow_the_per_evaluation_rule_of_the_lesson_builder() -> None:
    from maq_api.routes import research_learning as rl

    def content(stress_net: float) -> dict[str, Any]:
        runs = [{"role": "gating", "evidence": "g" * 64, "net": 1.0},
                {"role": "stress", "scenario": "combined_stress", "evidence": "s" * 64, "net": stress_net},
                {"role": "stress", "scenario": "costs_x3", "evidence": "t" * 64, "net": -9.0}]  # fmt: skip
        return {"outcome": {"evaluations": {"v": {"stages": {"development": {"runs": runs}}}}}}

    found = rl._stress_pairs(
        [("rc-0001", content(-2.0)), ("rc-0002", content(-2.0)), ("rc-0003", content(-3.0))]
    )
    # the first stress run with a net of each evaluation; distinct pairs kept in campaign order
    assert found == {"g" * 64: [{"scenario": "combined_stress", "net": -2.0},
                                {"scenario": "combined_stress", "net": -3.0}]}  # fmt: skip


def test_the_learning_route_builds_each_record_once_and_answers_as_separate_builds(
    lab: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AQ #30: one GET /research/learning reads each record's trades once, prepares them once and diagnoses them once
    (shared by the comparison, the lessons, the daily returns and the learning monitor), and its answer equals the
    pieces built separately without any sharing."""
    from fastapi.encoders import jsonable_encoder

    from maq_api.research import lessons
    from maq_api.routes import research_learning as rl

    from . import test_research_engine_external as ext

    out, dataset = _engine_run("base")
    i = ext.job_for(dataset, ext.costs_v2("base"))
    output = {"result": out, "result_sha256": runner.result_sha256(out)}
    data = evidence.build_docker_bundle(i["job"], output, image=IMAGE, instrument="XAUUSD", timeframe="M5",
                                        authorization="authorized_dev", generated_at=AT)  # fmt: skip
    second = lab.post(f"{API}/evidence/import", json={"filename": "c.zip", **reauth(lab),
                                                      "content_b64": base64.b64encode(data).decode()})  # fmt: skip
    assert second.status_code in (200, 201), second.text
    ids = [imported(lab, "synthetic")["evidence_id"], second.json()["evidence_id"]]
    calls: dict[str, list[str]] = {"rows": [], "prepare": [], "build": []}
    rows_of, prepare_of, build_of = rl._rows, diagnostics._prepare, diagnostics.build

    def counted_rows(db: Any, evidence_id: str) -> list[dict[str, Any]]:
        calls["rows"].append(evidence_id)
        return rows_of(db, evidence_id)

    def counted_prepare(items: Any) -> list[dict[str, Any]]:
        calls["prepare"].append("x")
        return prepare_of(items)

    def counted_build(record: Any, items: Any, **kw: Any) -> dict[str, Any]:
        calls["build"].append(str(record["evidence_id"]))
        return build_of(record, items, **kw)

    listings: list[str] = []

    def counted(name: str, function: Any) -> Any:
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            listings.append(name)
            return function(*args, **kwargs)

        return wrapper

    originals = [(rl, "_rows", rows_of), (diagnostics, "_prepare", prepare_of), (diagnostics, "build", build_of),
                 (rl.hyp, "listing", rl.hyp.listing), (rl.exps, "listing", rl.exps.listing),
                 (rl.exps, "stress_scenarios", rl.exps.stress_scenarios)]  # fmt: skip
    monkeypatch.setattr(rl, "_rows", counted_rows)
    monkeypatch.setattr(diagnostics, "_prepare", counted_prepare)
    monkeypatch.setattr(diagnostics, "build", counted_build)
    monkeypatch.setattr(rl.hyp, "listing", counted("hypotheses", rl.hyp.listing))
    monkeypatch.setattr(rl.exps, "listing", counted("experiments", rl.exps.listing))
    monkeypatch.setattr(rl.exps, "stress_scenarios", counted("stress", rl.exps.stress_scenarios))
    response = lab.get(f"{API}/learning")
    assert response.status_code == 200, response.text
    assert sorted(calls["rows"]) == sorted(calls["build"]) == sorted(ids)  # each record once
    assert calls["prepare"] == ["x"] * len(ids)
    # the hypotheses, experiments and stress scenarios are read once per request (also for every version's
    # pre-registered predictions in the qualification)
    assert sorted(listings) == ["experiments", "hypotheses", "stress"]
    # a record outside the comparison window is read for the ledger and for the monitor: still once
    for seen in calls.values():
        seen.clear()
    monkeypatch.setattr(rl, "MAX_COMPARED", 1)
    narrow = lab.get(f"{API}/learning")
    assert narrow.status_code == 200 and narrow.json()["development"] == response.json()["development"]
    assert narrow.json()["qualification"] == response.json()["qualification"]
    assert sorted(calls["rows"]) == sorted(calls["build"]) == sorted(ids) and calls["prepare"] == ["x"] * len(ids)
    monkeypatch.setattr(rl, "MAX_COMPARED", 200)
    body = response.json()
    for target, name, original in originals:
        monkeypatch.setattr(target, name, original)
    ctx = lab.app.state.context  # type: ignore[attr-defined]
    with ctx.database.session() as db:  # every piece rebuilt on its own (no shared reads)
        corpus, monitor = rl._corpus(db), rl.campaigns_monitor(db)
        separate = {"comparison": diagnostics.compare(corpus["diagnostics"]), "refused": corpus["refused"],
                    "lessons": corpus["lessons"], "development": monitor}  # fmt: skip
        standalone = [
            x
            for e in ids
            for x in lessons.build(rl._record(db.get(rl.ResearchEvidence, e)), rl._rows(db, e))
        ]
    assert {k: body[k] for k in separate} == jsonable_encoder(separate)
    assert sorted(x["lesson_id"] for x in corpus["lessons"]) == sorted(
        x["lesson_id"] for x in standalone
    )
    assert sorted(r["evidence_id"] for r in body["development"]["records"]) == sorted(ids)
    # daily returns of the non-synthetic record only, from the shared trades
    assert set(corpus["returns"]) == {ids[1]}

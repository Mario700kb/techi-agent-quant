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

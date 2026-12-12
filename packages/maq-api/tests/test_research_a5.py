"""A5 complete: spans (OD-18), profiles (OD-16), trial accounting (OD-17), validator (OD-09), lessons, AI agents and the
research dossier (OD-19). SYNTHETIC fixtures only: no broker, no paid AI call, no protected hold-out data."""

from __future__ import annotations

import base64
import dataclasses
import json
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from maq_api.db.models import ResearchEvidence
from maq_api.research import agents, evidence, firewall, lessons, profiles, spans, trial_ledger
from maq_api.research.jobs import JobError, submit
from research_engine import runner, validator
from tests.auth_support import PASSWORD, fresh_code

from .test_research_engine_runner import inputs
from .test_research_evidence import AT, IMAGE
from .test_research_learning import record, rows, trade

API = "/api/v1/research"
REPO = Path(__file__).resolve().parents[3]


# ---------------------------------------------------------------------------- OD-18 spans and the firewall
def test_spans_take_the_most_restrictive_class_and_fail_closed() -> None:
    assert spans.classify("2024-03-01", "2024-04-01")["span_class"] == "D"
    assert (
        spans.classify("2025-09-01", "2025-10-15")["span_class"] == "C"
    )  # touches the reused OOS window
    assert spans.classify("2026-08-01", "2026-08-12")["span_class"] == "H"
    # A6 (operator decision 2026-12-03): candidate V 2022-2023 reserved (protected, not eligible); HistData D reserved
    assert spans.classify("2023-01-01", "2023-02-01")["span_class"] == "V"
    assert spans.classify("2018-03-01", "2018-04-01")["span_class"] == "D"
    assert (
        spans.classify("2018-03-01", "2018-04-01")["generator_visible_window"] is False
    )  # reserved D
    assert spans.classify("2021-12-31T06:00", "2022-01-02")["span_class"] == "U"  # the D/V embargo
    assert (
        spans.classify("2017-06-01", "2017-07-01")["span_class"] == "U"
    )  # unregistered: not visible
    assert (
        spans.register()["validation_spans"] == ["xauusd-histdata-v-candidate"]
    )  # stage 2 (2026-12-12): the candidate V is eligible for the one-time validation workflow only
    for window, code in (
        (("2021-12-30", "2022-01-01"), "unclassified_refused"),
        (("2017-12-31", "2018-01-02"), "unclassified_refused"),
        (("2022-02-01", "2022-03-01"), "validation_span_refused"),
        (("2023-12-30", "2024-01-05"), "validation_span_refused"),
    ):  # warm-up into V
        with pytest.raises(spans.SpanRefused) as fail_closed:
            spans.assert_job_window(*window)
        assert fail_closed.value.code == code
    # stage 2 (2026-12-12): inside V a VALIDATION job window is accepted; every development window above stays refused
    assert spans.assert_job_window("2022-02-01", "2022-03-01", purpose="validation")["span_class"] == "V"
    assert (
        spans.assert_job_window("2025-09-20", "2025-09-30")["span_class"] == "C"
    )  # IS/OOS adjacency is not U
    with pytest.raises(spans.SpanRefused) as held:
        spans.assert_job_window("2026-08-01", "2026-08-12")
    assert held.value.code == "holdout_refused"
    with pytest.raises(spans.SpanRefused) as blocked:
        spans.assert_job_window("2024-01-01", "2024-02-01", purpose="validation")
    assert blocked.value.code == "validation_data_unavailable"


def test_the_generator_firewall_refuses_anything_but_development_data() -> None:
    ok = {
        "lessons": [{"span_class": "D", "generator_visible": True, "note": "IS window 2024-05-01"}]
    }
    assert firewall.check(ok, "generator")["checked"] > 0
    for bad, code in (
        ({"lessons": [{"span_class": "C", "generator_visible": True}]}, "span_not_visible"),
        ({"lessons": [{"span_class": "D", "generator_visible": False}]}, "not_generator_visible"),
        ({"x": {"dsr": 0.97}}, "forbidden_key"),
        ({"x": "OOS from 2025-10-01 looked good"}, "date_outside_development"),
        ({"x": "the hold-out 2026-09-01T00:00"}, "date_outside_development"),
    ):
        with pytest.raises(firewall.FirewallRefused) as refused:
            firewall.check(bad, "hypothesis_generation")
        assert refused.value.code == code
    assert firewall.check({"x": {"dsr": 0.97}}, "post_mortem")["generator_facing"] is False


#: the register version every recorded result embeds (runner span checks); the validator re-hashes results, so a
#: change makes recorded evidence reproduce as a mismatch: it needs a reproduction plan, never a silent edit
REGISTER_SHA256_PINNED = "bc61da428a3c4643e924f6235301c62b6cfb30bb54b2c67109023f15ed4c1159"


def test_h1d1_option_a_keeps_the_register_and_the_v_span_reserved() -> None:
    """H1-D1 stage 1 (operator direction 2026-12-08): option A is recorded in the code comment and A6 section 11 only;
    the register body and its sha are unchanged, the V span keeps its exact boundaries and stays reserved."""
    # stage 2 (2026-12-12): the active register is the prepared eligible body; the stage-1 body stays a recorded,
    # byte-identical version so that evidence recorded under it still reproduces (spans.REGISTER_VERSIONS)
    assert REGISTER_SHA256_PINNED in spans.REGISTER_VERSIONS
    assert spans.register_of(spans.RESERVED_V_SPANS)["sha256"] == REGISTER_SHA256_PINNED
    assert spans.REGISTER_SHA256 == spans.register()["sha256"] == spans.register_with_v_eligible()["sha256"]
    v = next(s for s in spans.SPANS if s.id == "xauusd-histdata-v-candidate")
    assert (v.span_class, v.status) == ("V", "eligible")
    assert (v.start, v.end) == (datetime(2022, 1, 3, tzinfo=UTC), datetime(2024, 1, 1, tzinfo=UTC))
    register = spans.register()
    assert register["validation_spans"] == ["xauusd-histdata-v-candidate"]
    assert "xauusd-histdata-v-candidate" not in register["reserved_spans"]
    touched = spans.validation_spans_touched("2023-12-29", "2024-01-02")
    assert touched == ["xauusd-histdata-v-candidate"]
    assert spans.validation_spans_touched("2024-01-01", "2024-02-01") == []


def test_a_validation_window_lies_inside_v_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """H1-D1 G1: once V is eligible, a window that also touches the adjacent factory IS (D) is refused, not run as V."""
    eligible = tuple(dataclasses.replace(s, status="eligible") if s.id == "xauusd-histdata-v-candidate" else s
                     for s in spans.SPANS)  # fmt: skip
    monkeypatch.setattr(spans, "SPANS", eligible)
    for v1_or_v2 in (("2023-08-02", "2023-12-30"), ("2022-01-03", "2023-02-01")):
        assert spans.assert_job_window(*v1_or_v2, purpose="validation")["span_class"] == "V"
    for window, code in (
        (("2023-08-02", "2024-03-01"), "validation_window_mixed"),  # V + factory IS (D)
        (("2023-01-15", "2023-03-01"), "validation_window_excluded"),  # techi-coverage/1
        (("2022-12-01", "2023-08-10"), "validation_window_excluded"),  # V1 + V2 across the gap
        (("2021-12-20", "2022-02-01"), "validation_data_unavailable"),  # D + embargo U + V
    ):
        with pytest.raises(spans.SpanRefused) as refused:
            spans.assert_job_window(*window, purpose="validation")
        assert refused.value.code == code
    # an eligible V never becomes development data
    with pytest.raises(spans.SpanRefused) as development:
        spans.assert_job_window("2022-02-01", "2022-03-01")
    assert development.value.code == "validation_span_refused"


def test_a_development_job_on_v_is_refused_at_submit(client: TestClient) -> None:
    """H1-D1 isolation: jobs.submit refuses a V window (synthetic spec; no bar is read)."""
    i = inputs(simple=True)
    window = {"start": "2022-06-01T00:00:00+00:00", "end": "2022-06-10T00:00:00+00:00"}
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db, pytest.raises(JobError) as refused:
        submit(db, {**i["job"], "window": window}, operator_id=None)
    assert refused.value.code == "validation_span_refused"


def test_the_firewall_finds_every_written_form_of_a_protected_date() -> None:
    """H1-D1 G4: keys, MT5-dotted and slashed dates, months, epoch numbers and list elements are checked too."""
    for bad in ({"x": "2022.03.15 10:00"}, {"x": "2022/03/15"}, {"2022-03-15": 1.0}, {"x": {"2023-07": 1}},
                {"x": "2022-03"}, {"x": "the gap 2023-02..07"}, {"x": 1647338400}, {"x": 1647338400000},
                {"x": ["OOS 2025-10-01"]}, {"x": [["2026-09-01"]]}, {"x": [1647338400]},
                {"x": "2021-12"}, {"x": "2025-09"}):  # fmt: skip
        with pytest.raises(firewall.FirewallRefused) as refused:
            firewall.check(bad, "generator")
        assert refused.value.code == "date_outside_development", bad
    ok = {
        "note": "IS 2024-05-01 and 2024.06.03 10:00",
        "month": "2024-05",
        "at": 1717200000,
        "bars": 283252,
        "price": 2650.15,
        "version": "v03.9.7 SF-XAU-M5-MOM-001",
        "flag": True,
        "2024-06-03": [1, "2024-07"],
    }
    assert firewall.check(ok, "generator")["checked"] > 0
    assert firewall.check({"x": "2022-03-15"}, "post_mortem")["generator_facing"] is False
    assert firewall.first_leak("windows 2024-05-01 and 2022.05.02") == ("V", "2022.05.02")
    assert firewall.validation_leak({"a": ["x 2022-05-01"]}) == "value.a[0]: 2022-05-01"
    assert firewall.validation_leak({"2023-12": 1}) == "key '2023-12': 2023-12"
    assert firewall.validation_leak({"a": 1647338400}) is not None
    # epoch numbers are refused only inside V or H: seeds, counts and sizes elsewhere pass
    epochs = {"seed": 1234567890, "c": 1760000000, "bytes": 1_000_000_000_000}
    assert firewall.check(epochs, "generator")["checked"] == 3
    with pytest.raises(firewall.FirewallRefused):
        firewall.check({"x": 1788000000}, "generator")  # 2026-08-29: hold-out
    assert firewall.validation_leak({"a": 1647338400}, epochs=False) is None
    # V only: hold-out and burned dates are other checks' business
    assert firewall.validation_leak({"a": "hold-out 2026-11-23", "b": "2025-10-01"}) is None


def test_worker_and_storage_boundaries_refuse_validation_spans(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    fake_v = spans.Span("v-test", "V", "XAUUSD", datetime(2026, 8, 3, tzinfo=UTC), datetime(2026, 8, 9, tzinfo=UTC),
                        "unseen", "test", "pretraining_possible")  # fmt: skip
    monkeypatch.setattr(spans, "SPANS", (*spans.SPANS, fake_v))
    i = inputs(simple=True)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        with pytest.raises(JobError) as refused:
            submit(db, i["job"], operator_id=None)
        assert refused.value.code == "validation_span_refused"
    # H1-D1 G1: this test V lies inside the reused OOS (C) span, so a validation window over it mixes V with C
    with pytest.raises(spans.SpanRefused) as mixed:
        spans.assert_job_window("2026-08-04", "2026-08-05", purpose="validation")
    assert mixed.value.code == "validation_window_mixed"


# ---------------------------------------------------------------------------- OD-16 profiles
def _path(nets: list[float]) -> list[dict[str, Any]]:
    start = datetime(2025, 3, 3, 12, tzinfo=UTC)
    return [{"net": n, "exit": start + timedelta(hours=6 * i)} for i, n in enumerate(nets)]


def test_research_records_every_breach_and_parity_stops_at_the_latch() -> None:
    path = _path([100, -150, -200, 50, -300, 400, 100])
    research = profiles.replay(path, "RESEARCH")
    parity = profiles.replay(path, "DEPLOYMENT_PARITY")
    assert research["trades_taken"] == 7 and research["latch"]["fired"] is False
    assert {b["code"] for b in research["breaches"]} >= {"latch_drawdown", "daily_loss"}
    assert parity["latch"]["fired"] is True and parity["trades_not_taken"] > 0
    assert parity["net_taken"] != research["net_taken"]
    assert research["promotion_eligible"] is False and parity["executes"] is False
    assert profiles.PARITY_LIMITS["g3_max_drawdown_fraction"] == 0.10  # G3 unchanged


# ---------------------------------------------------------------------------- OD-17 trial accounting
def _returns(seed: int, days: int = 30) -> dict[date, float]:
    base = date(2025, 1, 1)
    return {base + timedelta(days=d): ((d * 7 + seed * 13) % 11 - 5) / 1000 for d in range(days)}


def test_n_raw_counts_every_trial_once_and_n_eff_is_only_reported(client: TestClient) -> None:
    research = {"a" * 64: _returns(1), "b" * 64: _returns(2), "c" * 64: _returns(1)}
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        ledger = trial_ledger.accounting(db, research, reruns={"c" * 64})
    assert ledger["binding"] == "N_sel" and ledger["components"]["research_trials"] == 2  # OD-39
    assert ledger["components"]["technical_reruns_not_counted"] == 1
    assert ledger["n_raw"] == ledger["components"]["factory_runs"] + 2 + (
        ledger["components"]["holdout_looks"] or 0
    )
    assert ledger["reported"]["research_n_eff"]["n"] == 2
    dsr = trial_ledger.dsr_at_bases(_returns(3), ledger)
    assert dsr["binding_basis"] == "N_sel" and dsr["g4_status"] in ("pass", "conditional", "fail")
    assert trial_ledger.G4_MIN_DSR == 0.95


def test_n_eff_is_unavailable_without_shared_days() -> None:
    out = trial_ledger.n_eff([_returns(1, days=5), _returns(2, days=5)])
    assert out["n_eff"] is None and out["unavailable"]


# ---------------------------------------------------------------------------- lessons
def test_lessons_are_deterministic_observations_with_uncertainty_and_tiers() -> None:
    items = [
        trade(i, day=1 + i % 28, month=3 + i // 28, net=12.0 if i % 2 else -4.0, mfe=1.2, mae=0.4)
        for i in range(45)
    ]
    rec = record(window_start="2025-03-01T00:00:00+00:00", window_end="2025-05-01T00:00:00+00:00")
    reproduced = {"verdict": "reproduced"}
    first = lessons.build(rec, rows(items), reproduced)
    again = lessons.build(rec, rows(list(reversed(items))), reproduced)
    assert [x["lesson_id"] for x in first] == [x["lesson_id"] for x in again] and first
    lesson = first[0]
    assert (
        lesson["tier"] == "G"
        and lesson["generator_visible"] is True
        and lesson["span_class"] == "D"
    )
    assert lesson["uncertainty"]["sample_size"] > 0 and "proposed_hypothesis" in lesson
    assert lessons.OBSERVATIONAL in lesson["limitations"] and lesson["validation_requirements"]
    unvalidated = lessons.build(rec, rows(items), None)
    assert all(x["tier"] == "X" and "no reproduced validator result" in x["not_generator_visible_because"]
               for x in unvalidated)  # fmt: skip
    contaminated = lessons.build(record(window_start="2025-10-01T00:00:00+00:00", window_end="2025-11-01T00:00:00+00:00"),
                                 rows([{**t, "entry_time": t["entry_time"].replace("2025-03", "2025-10")
                                        .replace("2025-04", "2025-10"), "exit_time": t["exit_time"].replace("2025-03", "2025-10")
                                        .replace("2025-04", "2025-10")} for t in items]), reproduced)  # fmt: skip
    assert all(x["tier"] == "X" for x in contaminated)
    projection = lessons.tier_g(first)
    assert projection and set(projection[0]) == {"lesson_id", "strategy_version", "span_class", "generator_visible",
                                                 "pattern", "metrics", "uncertainty", "proposed_hypothesis"}  # fmt: skip
    assert firewall.check({"lessons": projection}, "generator")["checked"] > 0


# ---------------------------------------------------------------------------- AI agents (fakes only)
def test_agent_requests_respect_the_firewall_and_answers_must_cite_their_payload() -> None:
    items = [
        trade(i, day=1 + i % 28, month=3 + i // 28, net=12.0 if i % 2 else -4.0) for i in range(45)
    ]
    rec = record(window_start="2025-03-01T00:00:00+00:00", window_end="2025-05-01T00:00:00+00:00")
    built = lessons.build(rec, rows(items), {"verdict": "reproduced"})
    with pytest.raises(agents.AgentRefused) as none:
        agents.build_request("hypothesis_generation", lessons.build(rec, rows(items), None))
    assert none.value.code == "no_tier_g_lessons"
    req = agents.build_request("hypothesis_generation", built)
    assert req["firewall"]["generator_facing"] is True and req["generator_visible_output"] is True
    post = agents.build_request("risk_review", built, [])
    assert post["generator_visible_output"] is False
    est = agents.estimate(req, None)
    assert est["usd_max"] is None and est["within_budget"] is False  # unpriced: refused
    gate = agents.gates(
        server_ceiling=True, panel_switch=True, priced=True, within_budget=True, authorized=True
    )
    assert gate["paid_run_allowed"] is False and gate["refused_by"] == ["released"]
    answer = {"claims": [{"claim": "the first lesson is a failure pattern", "cited_fields": ["context.lessons[0].pattern"],
                          "confidence": 0.6}]}  # fmt: skip
    out = agents.run(req, client=lambda _r: json.dumps(answer), gate=gate)  # the test seam only
    assert out["generator_visible"] is True and out["answer"]["claims"][0]["confidence"] == 0.6
    bad = {"claims": [{"claim": "made up", "cited_fields": ["context.nothing"], "confidence": 0.9}]}
    with pytest.raises(agents.AgentRefused) as unresolved:
        agents.run(req, client=lambda _r: json.dumps(bad), gate=gate)
    assert unresolved.value.code == "unresolved_citation"
    quarantined = agents.run(post, client=lambda _r: json.dumps({"risks": []}), gate=gate)
    assert quarantined["quarantined"] is True and quarantined["generator_visible"] is False


# ---------------------------------------------------------------------------- OD-09 validator
def _validator_inputs() -> tuple[dict[str, bytes], dict[str, Any]]:
    i = inputs(simple=True)
    result = runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"])
    output = {"result": result, "result_sha256": runner.result_sha256(result)}
    files = {"job.json": runner.canonical(i["job"]), "strategy.json": i["strategy"], "dataset.csv": i["dataset"],
             "costs.json": i["costs"], "expected.json": runner.canonical(output)}  # fmt: skip
    return files, output


def test_the_validator_reproduces_refuses_and_never_overwrites(tmp_path: Path) -> None:
    files, _ = _validator_inputs()
    ok = validator.validate(files, apply_limits=False)
    assert (
        ok["verdict"] == "reproduced"
        and ok["span"]["span_class"] == "C"
        and ok["resources"]["wall_seconds"] >= 0
    )
    expected = json.loads(files["expected.json"])
    tampered = {**files, "expected.json": runner.canonical({**expected, "result_sha256": "0" * 64})}
    assert validator.validate(tampered, apply_limits=False)["verdict"] == "mismatch"
    assert (
        validator.validate(files, purpose="validation", apply_limits=False)["detail"]
        == "validation_data_unavailable"
    )
    slow = validator.validate(files, apply_limits=False, limits={"wall_seconds": 1},
                              run=lambda *a: time.sleep(3) or {})  # fmt: skip
    assert slow["verdict"] == "timeout"
    path = validator.write_once(tmp_path, ok)
    assert json.loads(path.read_bytes())["validation_id"] == ok["validation_id"]
    with pytest.raises(FileExistsError):
        validator.write_once(tmp_path, ok)


def test_the_validator_compose_file_is_isolated() -> None:
    doc = yaml.safe_load((REPO / "compose.research-validator.yaml").read_text())
    svc = doc["services"]["research-validator"]
    assert svc["network_mode"] == "none" and svc["read_only"] is True and svc["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in svc["security_opt"] and svc["user"] == "10001:10001"
    assert (
        svc["pids_limit"] and svc["mem_limit"] and svc["cpus"] and svc["profiles"] == ["validator"]
    )
    assert "secrets" not in svc and "networks" not in svc and "ports" not in svc
    mounts = {v["target"]: v for v in svc["volumes"]}
    assert mounts["/in"]["read_only"] is True and "docker.sock" not in json.dumps(svc)


# ---------------------------------------------------------------------------- routes: experiments, validations, dossier
def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


@pytest.fixture
def lab(make_client: Any, tmp_path: Path) -> TestClient:
    client: TestClient = make_client(research_evidence_dir=tmp_path / "store")
    return client


def _import(lab: TestClient, authorization: str = "authorized_dev") -> tuple[str, dict[str, bytes]]:
    files, output = _validator_inputs()
    bundle = evidence.build_docker_bundle(json.loads(files["job.json"]), output, image=IMAGE, instrument="XAUUSD",
                                          timeframe="M5", authorization=authorization, generated_at=AT)  # fmt: skip
    body = {"filename": "b.zip", "content_b64": base64.b64encode(bundle).decode(), **reauth(lab)}
    response = lab.post(f"{API}/evidence/import", json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()["evidence_id"], files


def test_validation_results_are_bound_to_their_evidence(lab: TestClient) -> None:
    evidence_id, files = _import(lab)
    result = validator.validate(files, apply_limits=False)
    recorded = lab.post(
        f"{API}/validations", json={"evidence_id": evidence_id, "result": result, **reauth(lab)}
    )
    assert recorded.status_code == 201, recorded.text
    forged = {**result, "verdict": "reproduced", "detail": "edited"}
    bad = lab.post(
        f"{API}/validations", json={"evidence_id": evidence_id, "result": forged, **reauth(lab)}
    )
    assert bad.status_code == 422 and "recompute" in bad.json()["message"]
    other = validator.validate(
        {**files, "expected.json": b'{"result":{},"result_sha256":"x"}'}, apply_limits=False
    )
    unbound = lab.post(
        f"{API}/validations", json={"evidence_id": evidence_id, "result": other, **reauth(lab)}
    )
    assert unbound.status_code == 422 and "result.json" in unbound.json()["message"]
    learning = lab.get(f"{API}/learning").json()
    assert learning["validations"][evidence_id]["verdict"] == "reproduced"
    assert (
        learning["trial_accounting"]["binding"] == "N_sel"
        and learning["spans"]["validation_spans"] == ["xauusd-histdata-v-candidate"]
    )
    assert (
        learning["agents"]["gates"]["released"] is False
        and "validation_data" in learning["blocked"]
    )
    assert all(
        x["span_class"] == "C" and x["tier"] == "X" for x in learning["lessons"]
    )  # the fixture window is C


def test_experiments_are_append_only_and_classify_their_trials(lab: TestClient) -> None:
    evidence_id, _ = _import(lab)
    ctx = lab.app.state.context  # type: ignore[attr-defined]
    with (
        ctx.database.session() as db
    ):  # a technical rerun: same strategy, configuration and dataset
        original = db.get(ResearchEvidence, evidence_id)
        assert original is not None
        clone = ResearchEvidence(
            **{c.name: getattr(original, c.name) for c in ResearchEvidence.__table__.columns}
        )
        clone.evidence_id, clone.duplicate_key, clone.bundle_sha256 = "9" * 64, "8" * 64, "7" * 64
        db.add(clone)
        second = ResearchEvidence(
            **{c.name: getattr(original, c.name) for c in ResearchEvidence.__table__.columns}
        )
        second.evidence_id, second.duplicate_key, second.bundle_sha256 = (
            "6" * 64,
            "5" * 64,
            "4" * 64,
        )
        db.add(second)
    body = {"title": "S01 momentum", "purpose": "development", "profile": "RESEARCH",
            "trials": [{"evidence_id": evidence_id, "kind": "independent_hypothesis"}]}  # fmt: skip
    assert (
        lab.post(
            f"{API}/experiments", json={**body, "purpose": "validation", **reauth(lab)}
        ).status_code
        == 422
    )
    assert (
        lab.post(
            f"{API}/experiments", json={**body, "profile": "UNCAPPED", **reauth(lab)}
        ).status_code
        == 422
    )
    created = lab.post(f"{API}/experiments", json={**body, **reauth(lab)})
    assert created.status_code == 201, created.text
    key = created.json()["key"]
    twice = lab.post(f"{API}/experiments", json={**body, "title": "again", **reauth(lab)})
    assert twice.status_code == 422 and "already belongs" in twice.json()["message"]
    rerun = {"trials": [{"evidence_id": "9" * 64, "kind": "technical_rerun", "parent": evidence_id}],
             "base_version": 1, "note": "a reproduction run"}  # fmt: skip
    appended = lab.post(f"{API}/experiments/{key}/trials", json={**rerun, **reauth(lab)})
    assert appended.status_code == 201, appended.text
    assert [t["kind"] for t in appended.json()["content"]["trials"]] == [
        "independent_hypothesis",
        "technical_rerun",
    ]
    later = {
        "trials": [{"evidence_id": "6" * 64, "kind": "variant"}],
        "base_version": 1,
        "note": "a variant run",
    }
    stale = lab.post(f"{API}/experiments/{key}/trials", json={**later, **reauth(lab)})
    assert (
        stale.status_code == 409
    )  # base_version 1 is no longer the latest: nothing is overwritten
    accounting = lab.get(f"{API}/learning").json()["trial_accounting"]
    assert (
        accounting["components"]["research_trials"] == 2  # the unregistered clone counts too
        and accounting["components"]["technical_reruns_not_counted"] == 1
    )


def test_the_dossier_and_agent_routes_never_call_or_promote(lab: TestClient) -> None:
    evidence_id, _ = _import(lab)
    strategy = lab.get(f"{API}/evidence/{evidence_id}").json()["strategy_version"]
    dossier = lab.get(f"{API}/strategies/{strategy}")
    assert dossier.status_code == 200, dossier.text
    body = dossier.json()
    assert body["lifecycle_state"] is None and body["generator_context"]["sent"] is False
    dsr = body["dsr"][evidence_id]
    assert "never automatic" in body["promotion"]
    assert dsr.get("binding_basis") == "N_sel" or dsr["available"] is False
    assert lab.get(f"{API}/strategies/{'f' * 64}").status_code == 404
    est = lab.post(f"{API}/agents/estimate", json={"role": "risk_review", "evidence_ids": [evidence_id],
                                                  "model": "claude-sonnet-5-5"})  # fmt: skip
    assert est.status_code == 200, est.text
    e = est.json()
    assert (
        e["called"] is False
        and e["gates"]["paid_run_allowed"] is False
        and e["estimate"]["usd_max"] is not None
    )
    hyp = lab.post(f"{API}/agents/estimate", json={"role": "hypothesis_generation", "evidence_ids": [evidence_id],
                                                  "model": "claude-sonnet-5-5"})  # fmt: skip
    assert (
        hyp.status_code == 422 and hyp.json()["error"] == "no_tier_g_lessons"
    )  # C-span evidence never feeds it
    run = lab.post(
        f"{API}/agents/run",
        json={"role": "risk_review", "evidence_ids": [evidence_id], "model": "x"},
    )
    assert run.status_code == 403 and run.json()["error"] == "paid_research_disabled"
    assert lab.get(f"{API}/agents").json()["gates"]["released"] is False
    assert lab.get(f"{API}/spans").json()["format"] == "techi-span/1"

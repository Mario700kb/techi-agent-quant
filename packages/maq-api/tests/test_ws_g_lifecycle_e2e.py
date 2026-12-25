"""WS-G (Research Intelligence Master, 2026-12-11): end-to-end acceptance of the research campaign lifecycle.

Everything runs through the REAL lifecycle seams the existing integration tests use: ``campaigns.create`` (and the
wizard's ``campaign_wizard.validate``), ``campaigns.tick``, ``campaigns.ai_step`` answered by a MOCKED provider
(``FakeModel``: the only completion function ever handed to the AI step), the in-process research worker
(``test_research_campaigns._work``: lease, the real research engine, evidence import) and
``campaigns.create_continuation``. Nothing is faked downstream of the provider: candidates are validated and registered
by the factory, the variants of the Python optimizer are registered by ``optimization_cycle``, every backtest is run by
the research engine on SYNTHETIC bars and judged by the UNALTERED gates (``qualification.gates``, G5 = 100,
``campaigns.parent_sample`` = the real development-stage G5 requirement; this module never patches them).

The development and robustness datasets are SYNTHETIC MT5 exports with a designed breakout pattern
(``ws_g_support.pattern_export``): invented bars, registered with ``source="synthetic"``, never financial evidence.
They exist so that one candidate genuinely reaches the G5 sample with a positive gross and passes the development
stage; nothing about a market follows from them.

The steps and the campaigns that prove them:

1. ``test_step1_*``: a swing campaign is validated and created through the wizard's validate path and ``create``; the
   style resolves the default profile's financing derivative (D-1) and the backend reports the effective allocation
   (D-2); the first tick queues a techi-generator/9 request.
2. ``test_steps_2_3_6_*`` (campaign A, hybrid, generator 8): the mocked provider returns three valid candidates with
   parameter spaces; the Python optimizer runs one cycle on the eligible elite (160 trades, positive gross) and its
   variants' jobs execute; the development pass proceeds to robustness on the second D dataset; the exploratory PAPER
   rule is evaluated (no enrollment, no promotion, no lock change); A stops with ``development_candidate``.
3. ``test_step4_*`` (campaign B after A): B's initial request carries A's diagnostic lessons (an insufficient-sample
   lesson of A's 17-trade version) and the mechanism guidance built from A; B's own versions are below the G5
   sample, so Python never starts (the recorded reason) and the campaign stops with ``no_eligible_parent`` and
   NO_QUALIFIED_CANDIDATE.
4. ``test_step5_*`` (continuation C of an AI-only campaign A' without a development pass): an ineligible parent is
   refused before any draft (D-3); a continuation from the eligible, development-failing M (160 trades, positive
   gross) carries its parameter space (D-5), explores it in Python first, then asks the mocked provider for a
   structural improvement whose candidate without the v8 explanation is refused and whose explained candidate is
   registered and backtested; C stops with ``iteration_limit``. (A continuation of A itself cannot show this: it
   carries A's elite, which passed the development stage, so ``improvement_stop`` answers ``development_candidate``
   before any round; ``test_regression_*`` pins the refusal added for that case.)
5. ``test_step7_*`` (campaign D): the initial call leaves less than one call's output floor; the excluded
   negative-gross parent is recorded (``python_parent``) and D stops with ``budget_exhausted``.

Every test asserts that no network socket, paid completion or broker write was attempted and that the qualification
policy, G5 and the parent sample are the reviewed values.
"""

from __future__ import annotations

import copy
import json
import socket
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import (
    ExecutionDeal,
    ExecutionOrder,
    FactoryCampaign,
    FactoryCandidate,
    FactoryStrategyVersion,
    ResearchJob,
    SignalPaperTrade,
    StrategyApprovalRequest,
    StrategyLifecycleEvent,
)
from maq_api.factory import candidates as cands
from maq_api.factory import generator, research_lab
from maq_api.research import (
    campaigns,
    datasets,
    dev_lessons,
    exploratory_paper,
    firewall,
    importer,
    qualification,
)
from maq_api.services import campaign_wizard, research_costs, research_datasets
from maq_api.services import config_versions as cv
from maq_core import safety
from research_engine import runner

from . import test_research_campaigns as _rc
from .test_factory_generator import FakeModel, answer, proposal
from .test_factory_mtf_campaign import _db, family_setup, snapshot
from .test_research_engine_external import CONTRACT, PROFILE, PROFILE_SHA
from .test_research_factory_integration import MODEL, _child_pre, _limits
from .test_research_h7_completion import _stage, financed_profile, swing
from .test_ws_de_generator_v8 import EXPLANATION
from .ws_g_support import first_utc, pattern_export

__all__ = ["swing"]  # the H7 swing fixture, re-used from its module

# ---------------------------------------------------------------------------- the reviewed values (never patched)
GATES = qualification.gates
POLICY = copy.deepcopy(qualification.POLICY)
DEV_POLICY = copy.deepcopy(dev_lessons.POLICY)
PARENT_SAMPLE = campaigns.parent_sample
LOCKS = (
    safety.BROKER_WRITES_LOCKED,
    safety.MANUAL_DEMO_WRITES_ENABLED,
    safety.AUTO_DEMO_WRITES_ENABLED,
)


def _gates_untouched() -> None:
    assert qualification.gates is GATES and qualification.POLICY == POLICY
    assert (
        qualification.G5_MIN_TRADES == 100
        and qualification.min_trades("development_candidate") == 100
    )
    assert (
        campaigns.parent_sample is PARENT_SAMPLE
        and campaigns.parent_sample() == qualification.G5_MIN_TRADES
    )
    assert dev_lessons.POLICY == DEV_POLICY and dev_lessons.POLICY["min_trades"] == 30
    assert (
        qualification.exploratory_paper_eligible is not None
        and exploratory_paper.EXPLORATORY_PAPER_RELEASED is False
    )
    assert (
        safety.BROKER_WRITES_LOCKED,
        safety.MANUAL_DEMO_WRITES_ENABLED,
        safety.AUTO_DEMO_WRITES_ENABLED,
    ) == LOCKS
    assert LOCKS == (True, False, False) and safety.broker_writes_permitted() is False


@pytest.fixture
def isolated(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, list[str]]]:
    """Fails (and records) every network connection, paid completion and broker write the lifecycle could attempt.
    The test client is in process (ASGI): no socket is needed by any legitimate step."""
    attempts: dict[str, list[str]] = {"network": [], "paid": [], "broker": []}

    def refuse(kind: str) -> Callable[..., Any]:
        def _refused(*args: Any, **kwargs: Any) -> Any:
            attempts[kind].append(repr(args[:2])[:120])
            raise AssertionError(f"WS-G: a {kind} call was attempted")

        return _refused

    monkeypatch.setattr(socket.socket, "connect", refuse("network"))
    monkeypatch.setattr(socket.socket, "connect_ex", refuse("network"))
    monkeypatch.setattr(socket, "create_connection", refuse("network"))
    monkeypatch.setattr(campaigns, "paid_completion", refuse("paid"))
    monkeypatch.setattr(safety, "require_broker_write", refuse("broker"))
    import anthropic

    monkeypatch.setattr(anthropic, "Anthropic", refuse("paid"))
    yield attempts
    assert attempts == {"network": [], "paid": [], "broker": []}
    _gates_untouched()


# ---------------------------------------------------------------------------- the synthetic world
@pytest.fixture
def gw(make_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
       isolated: dict[str, list[str]]) -> dict[str, Any]:  # fmt: skip
    """A generator-ready M15 template (the factory integration world), a SYNTHETIC D development dataset in
    ``xauusd-factory-is`` (2024-02) and a second SYNTHETIC D dataset in ``xauusd-histdata-d`` (2019-02) for the
    robustness stage, both registered; the base and combined_stress cost documents of the synthetic profile staged."""
    client, _m5, m15, data, _ = family_setup(make_client)
    snapshot(client, m15, data, "M15")
    actor = _rc._actor(client)
    store = _rc.Store(tmp_path / "store")
    shas = []
    for raw in (
        pattern_export(first_utc(2024, 2, 5), 5500, seed=1),
        pattern_export(first_utc(2019, 2, 4), 5500, seed=2),
    ):
        with _db(client).session() as db:
            manifest = datasets.build(
                raw, source="synthetic", provenance="test", timezone_rule="fixed_+02"
            )
            research_datasets.register(db, actor, manifest)
        (store.root / "datasets" / manifest["sha256"]).write_bytes(raw)
        shas.append(manifest["sha256"])
    for scenario in ("base", "combined_stress"):
        doc = runner.build_costs_v2(PROFILE, key="cp-0001", version=1, profile_sha256=PROFILE_SHA, scenario=scenario,
                                    timezone_rule="fixed_+02", contract=CONTRACT)  # fmt: skip
        sha = runner.sha256(doc)
        (store.root / "costs" / sha).write_bytes(doc)
        store.data["costs"][sha] = {"profile": "cp-0001", "scenario": scenario}
    monkeypatch.setattr(
        research_lab, "PAID_GENERATION_FROM_UI", True
    )  # the AI step's gate (answered by the mock)
    return {"client": client, "m15": m15, "actor": actor, "store": store, "dev": shas[0], "rob": shas[1],
            "ev": importer.EvidenceStore(tmp_path / "evidence"), "attempts": isolated}  # fmt: skip


# ---------------------------------------------------------------------------- candidates (mocked provider answers)
BREAKOUT_BUY = [
    {"op": "gt", "left": "close", "right": "hh20"},
    {"op": "gt", "left": "close", "right": "open"},
]
SPACE_E = [
    {"path": "exits.stop_loss_atr", "values": [1.0, 2.0]},
    {"path": "exits.take_profit_atr", "values": [2.5, 3.5]},
]
SPACE_M = [{"path": "exits.stop_loss_atr", "values": [0.5, 0.75]}]


def _candidate(**over: Any) -> dict[str, Any]:
    body = proposal(family="breakout", indicators=["atr14", "hh20"], evidence_refs=["mr:directional_balance"],
                    hypothesis="A close above the 20-bar high with a bullish candle continues for two bars.",
                    entries=[{"side": "buy", "all": list(BREAKOUT_BUY)}],
                    exits={"stop_loss_atr": 1.5, "take_profit_atr": 3.0, "max_bars": 2})  # fmt: skip
    body.update(over)
    return body


#: E: the eligible elite (160 trades, positive gross, passes the development stage on the synthetic pattern)
E = _candidate(parameter_space=SPACE_E)
#: L: the same rules inside a two-hour UTC window: 17 trades (below G5 and below the learning minimum)
L = _candidate(
    time_windows=[{"clock": "utc", "start": "08:00", "end": "10:00"}], parameter_space=SPACE_E
)
#: M: a tiny target: 160 trades, positive gross, net negative after costs (an eligible, development-failing parent)
M = _candidate(
    exits={"stop_loss_atr": 1.5, "take_profit_atr": 0.5, "max_bars": 2}, parameter_space=SPACE_M
)


def _window(start: str, end: str) -> dict[str, Any]:
    return _candidate(
        time_windows=[{"clock": "utc", "start": start, "end": end}], parameter_space=SPACE_E
    )


# ---------------------------------------------------------------------------- lifecycle helpers
def _spec_of(w: dict[str, Any], version: str) -> dict[str, Any]:
    with _db(w["client"]).session() as db:
        row = db.get(FactoryStrategyVersion, version)
        assert row is not None
        return dict(row.spec)


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if v is not None}
    return [_clean(v) for v in value] if isinstance(value, list) else value


def _state(w: dict[str, Any], key: str) -> dict[str, Any]:
    with _db(w["client"]).session() as db:
        return campaigns.latest(db, key)[1]


def _create(w: dict[str, Any], body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The wizard's validation (rolled back, records nothing) and then ``create``: the same answer, then the record."""
    with _db(w["client"]).session() as db:
        before = cv.document_count(db, campaigns.KIND)
        checked = campaign_wizard.validate(db, w["actor"], body, index=w["store"].index())
        db.rollback()
    assert checked["valid"] is True, checked["problems"]
    with _db(w["client"]).session() as db:
        assert cv.document_count(db, campaigns.KIND) == before  # validation never records
        key = str(campaigns.create(db, w["actor"], body)["key"])
        campaigns.act(db, w["actor"], key, "start")
        view = campaigns.summary(db, key, w["store"].index())
    return key, {"checked": checked, "summary": view}


def _drive(w: dict[str, Any], key: str, model: Any, rounds: int = 40) -> dict[str, Any]:
    """The production loop in process: tick, the api's AI step (the mocked provider only), the research worker."""
    lab = {"store": w["store"], "ev": w["ev"]}
    for _ in range(rounds):
        with _db(w["client"]).session() as db:
            campaigns.tick(db, key, store=w["store"])
        campaigns.ai_step(_db(w["client"]).session, key, lambda _name: model)
        _rc._work(w["client"], lab, authorization="authorized_dev")
        if _state(w, key)["status"] in campaigns.TERMINAL:
            break
    return _state(w, key)


def _body(w: dict[str, Any], name: str, *, robustness: bool = False, hybrid: bool = True, **limits: Any
          ) -> dict[str, Any]:  # fmt: skip
    """A NEW campaign as the create route sends it: no ``generator`` (the techi-generator/9 default) and no
    ``allocation_policy`` (techi-allocation-policy/1 recorded by default)."""
    return {"name": name, "mode": "generate", "strategies": [], "roles": {},
            "generation": {"model": MODEL, "templates": [w["m15"]], **({"hybrid": True} if hybrid else {})},
            "development": {"dataset": w["dev"], "cost_profile": "cp-0001", "gating_scenario": "base",
                            "stress_scenarios": ["combined_stress"]},
            "robustness": {"enabled": robustness, "dataset": w["rob"] if robustness else None},
            "limits": _limits(**limits), "exploratory_paper": {"auto_enroll": False, "max_strategies": 0},
            "seed": 1, "note": "WS-G synthetic acceptance (not financial evidence)"}  # fmt: skip


def _dev(state: dict[str, Any], version: str) -> dict[str, Any]:
    return dict(state["outcome"]["evaluations"][version]["stages"]["development"])


def _run(
    state: dict[str, Any], version: str, role: str = "gating", stage: str = "development"
) -> dict[str, Any]:
    runs = state["outcome"]["evaluations"][version]["stages"][stage]["runs"]
    return dict(next(r for r in runs if r["role"] == role))


def _first_campaign(w: dict[str, Any]) -> tuple[str, dict[str, Any], FakeModel, dict[str, Any]]:
    """Campaign A: hybrid, generator 8, robustness on the second D dataset; the mocked provider answers E, L, M."""
    body = _body(w, "ws-g first", robustness=True, max_generated=6, initial_generated=3, max_iterations=1,
                 max_variants_per_round=1, max_backtests=60, max_ai_usd=5.0, optimization_variants_per_parent=2,
                 max_optimization_variants=2)  # fmt: skip
    key, created = _create(w, body)
    model = FakeModel(answer(E, L, M))
    state = _drive(w, key, model)
    assert state["status"] == "completed", (
        state["status"],
        (state.get("outcome") or {}).get("stop"),
    )
    names = {}
    for g in state["generated"]:
        if g.get("origin") == campaigns.OPTIMIZATION_ORIGIN:
            continue
        spec = _spec_of(w, g["version"])
        tag = ("L" if (spec.get("filters") or {}).get("time_window") else
               "M" if spec["exits"]["take_profit_atr"] == 0.5 else "E")  # fmt: skip
        names[tag] = g["version"]
    assert set(names) == {"E", "L", "M"}
    return key, state, model, {**created, "names": names}


# ---------------------------------------------------------------------------- 1. validate / create (D-1 / D-2)
def test_step1_a_swing_campaign_is_validated_and_created_with_the_resolved_financing_and_backend_allocation(
    swing: dict[str, Any], isolated: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seam: ``campaign_wizard.validate`` (the code behind ``POST /research/campaigns/validate``) and ``campaigns.create``,
    then the first ``tick`` (no job can be planned before the generation answer; no provider call)."""
    w = swing
    with _db(w["client"]).session() as db:
        research_costs.create(
            db, w["actor"], {k: v for k, v in PROFILE.items() if k != "format"}
        )  # cp-0001: no swap
        research_costs.create(db, w["actor"], financed_profile())  # cp-0002 = cp-0001 + financing
    _stage(w, financed_profile(), "cp-0002", ("base", "combined_stress", "swap_stress"))
    index = w["store"].index()
    gen = {"model": MODEL, "templates": [w["h1"]], "style": "swing", "hybrid": True}
    limits = _limits(max_generated=6, initial_generated=2, max_iterations=1, max_variants_per_round=1,
                     max_backtests=60, max_ai_usd=5.0)  # fmt: skip
    body = {"name": "ws-g swing", "mode": "generate", "strategies": [], "roles": {}, "generation": gen,
            "development": {"dataset": w["dev"], "cost_profile": "cp-0001", "gating_scenario": "base",
                            "stress_scenarios": ["combined_stress"]},
            "robustness": {"enabled": False, "dataset": None}, "limits": limits,
            "exploratory_paper": {"auto_enroll": False, "max_strategies": 0}, "seed": 1, "note": None}  # fmt: skip
    with _db(w["client"]).session() as db:
        first = campaign_wizard.validate(db, w["actor"], body, index=index)
        db.rollback()
    # the frontend's cp-0001 body is refused, never substituted: the resolution names the financing derivative
    assert first["valid"] is False and first["problems"][0]["error"] == "style_evaluation_mismatch"
    resolved = first["evaluation"]["development"]
    assert resolved == {"cost_profile": "cp-0002", "gating_scenario": "base",
                        "stress_scenarios": ["combined_stress", "swap_stress"]}  # fmt: skip
    assert first["evaluation"]["financing"]["swap_application"] == "constant_current_specification"
    assert first["evaluation"]["staged"] == {
        "base": True,
        "combined_stress": True,
        "swap_stress": True,
    }
    fixed = {
        **body,
        "development": {**body["development"], **resolved},
        "limits": {**limits, "max_backtests": 4},
    }
    with _db(w["client"]).session() as db:
        tight = campaign_wizard.validate(db, w["actor"], fixed, index=index)
        db.rollback()
    # D-2: three development backtests per version (base + two stress scenarios), the Python room is computed by the
    # backend (the frontend's ``max_generated x 4`` is gone); a hybrid body without room names the required value
    alloc = tight["effective_allocation"]
    assert (
        alloc["format"] == campaigns.EFFECTIVE_ALLOCATION_FORMAT
        and alloc["backtests_per_version"] == 3
    )
    assert (
        tight["valid"] is False and tight["problems"][0]["error"] == "hybrid_backtests_insufficient"
    )
    assert f"at least {alloc['min_max_backtests']}" in tight["problems"][0]["message"]
    fixed["limits"] = {**limits, "max_backtests": alloc["default_max_backtests"]}
    with _db(w["client"]).session() as db:
        ok = campaign_wizard.validate(db, w["actor"], fixed, index=index)
        db.rollback()
    assert (
        ok["valid"] is True
        and ok["records"] is False
        and ok["evaluation"]["development"] == resolved
    )
    assert ok["effective_allocation"]["python_variants_first_opportunity"] >= 1
    with _db(w["client"]).session() as db:
        made = campaigns.create(db, w["actor"], fixed)
        key = str(made["key"])
        campaigns.act(db, w["actor"], key, "start")
        view = campaigns.summary(db, key, index)
    record = made["content"]["style_resolution"]
    assert record["format"] == campaigns.STYLE_RESOLUTION_FORMAT and record["matches"] is True
    assert record["resolved"] == resolved and "financing derivative" in record["reason"]
    assert made["content"]["generation"]["generator"] == campaigns.GENERATOR_V9
    assert (
        view["effective_allocation"]
        == ok["effective_allocation"]
        == campaigns.effective_allocation(fixed)
    )
    with _db(w["client"]).session() as db:
        campaigns.tick(db, key, store=w["store"])
    [request] = _state(w, key)[
        "ai"
    ]  # the lifecycle starts: one queued generator-9 request, nothing answered
    assert request["kind"] == "generate" and request["status"] == "pending"
    assert request["intelligence"]["format"] == generator.INTELLIGENCE_FORMAT
    with _db(w["client"]).session() as db:
        assert db.scalar(select(func.count()).select_from(ResearchJob)) == 0


# ---------------------------------------------------------------------------- 2. / 3. / 6. campaign A
def test_steps_2_3_6_v8_generation_python_optimization_robustness_and_exploratory_paper_rule(
    gw: dict[str, Any],
) -> None:
    """Seams: create / tick / ai_step (mocked provider) / the in-process worker running the real research engine."""
    w = gw
    key, state, model, made = _first_campaign(w)
    names = made["names"]
    e, low, m = names["E"], names["L"], names["M"]
    # 1. (again, on the hybrid body) the backend allocation the wizard reported is the created campaign's
    assert made["checked"]["effective_allocation"] == made["summary"]["effective_allocation"]
    assert made["summary"]["effective_allocation"]["python_variants_first_opportunity"] >= 1
    assert state["allocation_policy"] == campaigns.ALLOCATION_POLICY
    # 2. one generator-9 call (the mock), three valid candidates with their parameter spaces
    assert model.calls == 1 and model.answers == []
    [request] = [r for r in state["ai"] if r["kind"] == "generate"]
    assert request["status"] == "done" and len(request["versions"]) == 3
    assert request["intelligence"]["format"] == generator.INTELLIGENCE_FORMAT
    firewall.check({"intelligence": request["intelligence"]}, "generator")
    system, _prompt = model.prompts[0]
    assert system == generator.system_for("techi-generator/9", "M15")
    pre = _child_pre(w, key)
    assert pre["generator"]["version"] == "techi-generator/9" and pre["parent_campaign"] == key
    spaces = {g["version"]: g.get("parameter_space") for g in state["generated"]}
    assert spaces[e]["format"] == cands.PARAMETER_SPACE_FORMAT and spaces[m]["parameters"]
    # 3. the Python optimizer ran on the eligible elite: >= G5 sample, positive gross in base AND stress
    gating, stress = _run(state, e), _run(state, e, "stress")
    assert min(gating["trades"], stress["trades"]) >= qualification.G5_MIN_TRADES
    assert (
        gating["gross"] > 0
        and stress["gross"] > 0
        and campaigns.promise(state["outcome"]["evaluations"], e)["promising"]
    )
    [cycle] = state["optimization"]["cycles"]
    assert cycle["parent"] == e and cycle["space_root"] == e and len(cycle["versions"]) == 2
    python = [g for g in state["generated"] if g.get("origin") == campaigns.OPTIMIZATION_ORIGIN]
    assert [g["version"] for g in python] == cycle["versions"]
    with _db(w["client"]).session() as db:
        planned, _ = campaigns.plan(db, state, w["store"].index(), [e, *cycle["versions"]])
        jobs = {j.spec_sha256: j for j in db.scalars(select(ResearchJob))}
    for g in python:
        assert g["parent"] == e and g["optimization"]["changes"] and g["mechanism"]["signature"]
        # numbers only: the same entry rules (the registry writes absent operands as explicit nulls)
        assert _clean(_spec_of(w, g["version"])["entries"]) == _clean(_spec_of(w, e)["entries"])
        runs = _dev(state, g["version"])["runs"]
        assert {r["role"] for r in runs} == {"gating", "stress"} and all(
            r["evidence"] for r in runs
        )
        mine = [
            p for p in planned if p.strategy_version == g["version"] and p.stage == "development"
        ]
        assert mine and all(
            jobs[p.spec_sha256].state == "succeeded" for p in mine
        )  # the variants' jobs ran
    # the 17-trade version is never a Python parent (below the G5 sample): no cycle from it
    assert _run(state, low)["trades"] < qualification.G5_MIN_TRADES
    assert all(c["parent"] != low for c in state["optimization"]["cycles"])
    # 6. development pass -> robustness on the second D dataset -> the exploratory PAPER rule (evaluated, never acted on)
    evaluations = state["outcome"]["evaluations"]
    assert _dev(state, e)["status"] == "pass" and _dev(state, e)["reasons"] == []
    assert all(v == "pass" for r in _dev(state, e)["runs"] for v in r["gates"].values())
    robustness = evaluations[e]["stages"]["robustness"]
    assert robustness["status"] == "pass"
    with _db(w["client"]).session() as db:
        rob_runs = [db.get(ResearchJob, jobs[p.spec_sha256].id) for p in planned
                    if p.strategy_version == e and p.stage == "robustness"]  # fmt: skip
    assert len(rob_runs) == 2 and all(
        j is not None and j.spec["dataset"] == w["rob"] for j in rob_runs
    )
    assert _dev(state, low)["status"] == "fail" and "base: G5 fail" in _dev(state, low)["reasons"]
    assert _dev(state, m)["status"] == "fail" and "base: G1 fail" in _dev(state, m)["reasons"]
    assert "robustness" not in evaluations[m]["stages"]  # robustness only for development passes
    outcome = state["outcome"]
    assert outcome["result"] == "CANDIDATES" and outcome["evaluation"] == "complete"
    assert outcome["candidates"][0]["robustness"] == "pass"
    paper = {p["strategy_version"]: p for p in outcome["exploratory_paper"]}
    assert paper[e]["eligible"] is True and paper[e]["auto_enroll"] is False
    assert paper[e]["eligible"] == qualification.exploratory_paper_eligible(
        "pass", robustness["status"]
    )
    assert paper[m]["eligible"] is False and paper[m]["label"] == qualification.EXPLORATORY_LABEL
    with _db(w["client"]).session() as db:
        verdicts = campaigns.summary(db, key, w["store"].index())["verdicts"]
        assert (
            verdicts[e] == "robust_candidate"
        )  # never "qualified": no formal qualification record exists
        assert (
            cv.documents(db, exploratory_paper.KIND) == []
        )  # no enrollment (unreleased, auto_enroll off)
        for table in (
            StrategyLifecycleEvent,
            StrategyApprovalRequest,
            ExecutionOrder,
            ExecutionDeal,
            SignalPaperTrade,
        ):
            assert (
                db.scalar(select(func.count()).select_from(table)) == 0
            )  # no promotion, no order, no PAPER trade
    # 7. A stops because a version passed the development stage (the qualification workflow takes over)
    assert outcome["stop"]["reason"] == "development_candidate"


# ---------------------------------------------------------------------------- 4. cross-campaign learning (B after A)
def test_step4_a_second_campaign_learns_from_the_first_and_python_never_starts_without_an_eligible_parent(
    gw: dict[str, Any],
) -> None:
    """Seam: B's initial generation request (``tick`` -> ``initial_intelligence`` over A's recorded outcome) and the
    prompt the mocked provider receives; then B's own lifecycle (create / tick / ai_step / worker)."""
    w = gw
    first, _a, _model, made = _first_campaign(w)
    low = made["names"]["L"]
    body = _body(w, "ws-g second", max_generated=4, initial_generated=2, max_iterations=1, max_variants_per_round=1,
                 max_backtests=40, max_ai_usd=5.0)  # fmt: skip
    key, _ = _create(w, body)
    with _db(w["client"]).session() as db:
        campaigns.tick(db, key, store=w["store"])
    [request] = _state(w, key)["ai"]
    intel = request["intelligence"]
    lessons = campaigns.expand_lessons(
        intel["diagnostic_lessons"]["lessons"], intel["diagnostic_lessons"].get("shared")
    )
    from_first = [x for x in lessons if x["provenance"].get("campaign") == first]
    assert from_first and all(x["tier"] == "diagnostic" for x in from_first)
    [sample] = [x for x in from_first if x["kind"] == "insufficient_sample"
                and x["provenance"]["strategy_version"] == low]  # fmt: skip
    assert sample["facts"]["trades"] == 17 and sample["facts"]["development_sample_trades"] == 100
    assert (
        sample["facts"]["below_learning_minimum"] is True
        and sample["direction"] == "increase_trade_count"
    )
    # techi-generator/9: the mechanisms travel once, in HISTORY, with their rules (a version below the learning minimum of
    # 30 trades has no lesson there: it is only a diagnostic)
    assert "mechanism_guidance" not in intel
    history = request["history"]
    assert history["format"] == "techi-history/2"
    breakout = [x for x in history["tested_mechanisms"] if "breakout_level" in x["mechanism"]]
    assert breakout and breakout[0]["versions"] >= 2 and breakout[0]["rules"][0]["entries"]
    assert request["learning"]["diagnostic"]["by_kind"].get("insufficient_sample", 0) >= 1
    firewall.check({"intelligence": intel}, "generator")
    assert "p95" not in json.dumps(intel) and "G5" not in json.dumps(
        intel
    )  # no gate or percentile reaches the AI
    model = FakeModel(answer(_window("13:00", "15:00"), _window("16:00", "18:00")))
    state = _drive(w, key, model)
    _system, prompt = model.prompts[0]
    assert "DIAGNOSTIC_LESSONS (" in prompt and "HISTORY (" in prompt and f"#{low[:8]}" in prompt
    assert low not in prompt  # the full id stays in the record
    assert model.calls == 1 and state["status"] == "completed"
    versions = [g["version"] for g in state["generated"]]
    assert len(versions) == 2 and all(
        _run(state, v)["trades"] < qualification.G5_MIN_TRADES for v in versions
    )
    # 3. (ineligible branch) no parent reaches the G5 sample: Python never starts, the reason is recorded
    assert not (state.get("optimization") or {}).get("cycles")
    assert not [g for g in state["generated"] if g.get("origin") == campaigns.OPTIMIZATION_ORIGIN]
    assert (
        state["outcome"]["exploration"]["python"]
        == "no parent-eligible version has an untried parameter space"
    )
    with _db(w["client"]).session() as db:
        rows = campaigns.parent_candidates(db, state, state["outcome"]["evaluations"])
    assert {r["kind"] for r in rows} == {"ineligible"}
    assert all("below the development stage's G5 sample of 100" in r["reason"] for r in rows)
    # 6. nothing passes on a complete evaluation: NO_QUALIFIED_CANDIDATE; 7. stop reason no_eligible_parent
    assert (
        state["outcome"]["result"] == campaigns.NO_CANDIDATE
        and state["outcome"]["evaluation"] == "complete"
    )
    assert state["outcome"]["stop"]["reason"] == "no_eligible_parent"
    assert not [
        r for r in state["ai"] if r["kind"] == "improve"
    ]  # no paid round without an eligible parent


# ---------------------------------------------------------------------------- regression (D-3 completion)
def test_regression_an_ai_only_continuation_of_a_lineage_with_a_development_candidate_is_refused_before_any_draft(
    gw: dict[str, Any],
) -> None:
    """Found by WS-G: ``continuation_parents`` / ``continuation_body`` simulated only ``parent_candidates`` (D-3), so an
    AI-only continuation of campaign A from the eligible M (or by merit) was accepted, carried the elite E (development
    pass) and completed at its first tick with ``improvement_stop`` = ``development_candidate`` without any round.
    It is refused now, before any draft or reservation (409 ``development_candidate``); a hybrid continuation, whose
    Python exploration does not depend on that rule, is still accepted. The stop rule itself is unchanged."""
    w = gw
    first, _a, _model, made = _first_campaign(w)
    index = w["store"].index()
    choice = {
        "model": MODEL,
        "max_ai_usd": 5.0,
        "max_generated": 4,
        "max_iterations": 1,
        "max_variants_per_round": 1,
    }
    with _db(w["client"]).session() as db:
        documents = cv.document_count(db, campaigns.KIND)
        children = db.scalar(select(func.count()).select_from(FactoryCampaign))
        for parent in (made["names"]["M"], None):
            with pytest.raises(cv.VersionError) as refused:
                campaigns.create_continuation(db, w["actor"], first, index, parent=parent, **choice)
            assert (refused.value.status, refused.value.code) == (409, "development_candidate")
            assert "passed the development screen" in refused.value.message
        assert cv.document_count(db, campaigns.KIND) == documents  # no draft
        assert (
            db.scalar(select(func.count()).select_from(FactoryCampaign)) == children
        )  # no reservation
        # the read-only parents view announces the same AI-only refusal before any submission
        view = campaigns.continuation_parents(db, first, index)
        assert (view["ai_only_refusal"] or {}).get("code") == "development_candidate"
        hybrid = campaigns.continuation_body(
            db, first, index, parent=made["names"]["M"], hybrid=True, **choice
        )
    assert hybrid["generation"]["hybrid"] is True and made["names"]["E"] in hybrid["strategies"]


# ---------------------------------------------------------------------------- 5. continuation and v8 improvement
def test_step5_continuation_refuses_an_ineligible_parent_inherits_the_space_and_improves_structurally(
    gw: dict[str, Any],
) -> None:
    """Seams: an AI-only campaign A' (L, M: no development pass in the lineage), ``create_continuation`` (D-3 refusal
    before any draft; D-5 inherited space), then C's lifecycle: the tick's Python cycle on the inherited parent, the
    improvement request answered by the mocked provider (the factory's v8 validation refuses the candidate without an
    explanation), the worker for every new version."""
    w = gw
    body = _body(w, "ws-g lineage", hybrid=False, max_generated=2, initial_generated=2, max_iterations=0,
                 max_backtests=20, max_ai_usd=5.0)  # fmt: skip
    first, _ = _create(w, body)
    a = _drive(w, first, FakeModel(answer(L, M)))
    assert a["status"] == "completed" and a["outcome"]["stop"]["reason"] == "iteration_limit"
    names = {("L" if (_spec_of(w, g["version"]).get("filters") or {}).get("time_window") else "M"): g["version"]
             for g in a["generated"]}  # fmt: skip
    low, m = names["L"], names["M"]
    assert _run(a, m)["trades"] >= qualification.G5_MIN_TRADES and _dev(a, m)["status"] == "fail"
    index = w["store"].index()
    with _db(w["client"]).session() as db:
        documents = cv.document_count(db, campaigns.KIND)
        children = db.scalar(select(func.count()).select_from(FactoryCampaign))
        view = campaigns.continuation_parents(db, first, index)
        rows = {r["version"]: r for r in view["versions"]}
        assert (
            rows[low]["eligible"] is False
            and rows[low]["kind"] == "ineligible"
            and "G5 sample" in rows[low]["reason"]
        )
        assert rows[m]["eligible"] is True
        with pytest.raises(cv.VersionError) as refused:
            campaigns.create_continuation(db, w["actor"], first, index, model=MODEL, max_ai_usd=5.0, max_generated=4,
                                          max_iterations=1, max_variants_per_round=2, parent=low, hybrid=True)  # fmt: skip
        assert (refused.value.status, refused.value.code) == (422, "ineligible_parent")
        assert cv.document_count(db, campaigns.KIND) == documents  # no draft
        assert (
            db.scalar(select(func.count()).select_from(FactoryCampaign)) == children
        )  # no reservation, no call
        made_c = campaigns.create_continuation(db, w["actor"], first, index, model=MODEL, max_ai_usd=5.0,
                                               max_generated=4, max_iterations=1, max_variants_per_round=2, parent=m,
                                               hybrid=True, optimization_variants_per_parent=1,
                                               max_optimization_variants=1)  # fmt: skip
        key = str(made_c["key"])
        campaigns.act(db, w["actor"], key, "start")
    content = _state(w, key)
    assert (
        content["continuation"]["parent"] == m
        and content["generation"]["generator"] == campaigns.GENERATOR_V9
    )
    assert content["strategies"] == [m]  # M is its lineage's elite: nothing else is carried
    inherited = content["inherited_spaces"][
        m
    ]  # D-5: the continued version's own space, from the first campaign
    assert inherited["space_root"] == m and inherited["campaign"] == first
    assert (
        inherited["parameters"]
        == next(g for g in a["generated"] if g["version"] == m)["parameter_space"]["parameters"]
    )
    with _db(w["client"]).session() as db:
        jobs_before = {j.spec_sha256 for j in db.scalars(select(ResearchJob))}
    no_explanation = _candidate(exits={"stop_loss_atr": 1.5, "take_profit_atr": 2.5, "max_bars": 3})
    explained = _candidate(
        exits={"stop_loss_atr": 1.5, "take_profit_atr": 3.0, "max_bars": 3}, explanation=EXPLANATION
    )
    model = FakeModel(answer(no_explanation, explained))
    state = _drive(w, key, model)
    assert state["status"] == "completed", (
        state["status"],
        (state.get("outcome") or {}).get("stop"),
    )
    # Python first, on the inherited parent (its evidence reused, never re-run)
    [cycle] = state["optimization"]["cycles"]
    assert cycle["parent"] == m and cycle["space_root"] == m and len(cycle["versions"]) == 1
    assert _run(state, m)["evidence"] == _run(a, m)["evidence"]
    # then the structural AI round (techi-generator/9 with the improvement intelligence)
    [improve] = [r for r in state["ai"] if r["kind"] == "improve"]
    assert improve["status"] == "done" and len(improve["versions"]) == 1 and model.calls == 1
    [escalation] = state["optimization"]["escalations"]
    assert escalation["request"] == improve["id"] and escalation["reason"]
    intel = improve["intelligence"]
    assert intel["parent_evidence"]["parent_version"] == improve["source"]
    assert {
        "diagnostic_lessons",
        "mechanism_guidance",
        "sample_guidance",
        "directional_guidance",
    } <= set(intel)
    firewall.check({"intelligence": intel}, "generator")
    _system, prompt = model.prompts[0]
    assert "PARENT_EVIDENCE (" in prompt and generator.IMPROVEMENT_LINE in prompt
    with _db(w["client"]).session() as db:
        [child] = [
            c
            for c in db.scalars(select(FactoryCampaign))
            if c.preregistration.get("parent_campaign") == key
        ]
        assert child.preregistration["generator"]["version"] == "techi-generator/9"
        rows_c = {
            c.position: c
            for c in db.scalars(
                select(FactoryCandidate).where(FactoryCandidate.campaign_id == child.id)
            )
        }
    assert rows_c[1].status == "refused" and any(
        "explanation: required" in p for p in rows_c[1].problems
    )
    assert rows_c[2].status == "accepted"
    explanation = rows_c[2].research["explanation"]
    assert explanation["format"] == "techi-improvement-explanation/1"
    assert {
        k: explanation[k] for k in EXPLANATION
    } == EXPLANATION  # the five v8 fields, recorded as given
    new = improve["versions"][0]
    runs = _dev(state, new)["runs"]
    assert {r["role"] for r in runs} == {"gating", "stress"} and all(r["evidence"] for r in runs)
    with _db(w["client"]).session() as db:
        new_jobs = {j.spec_sha256 for j in db.scalars(select(ResearchJob))} - jobs_before
    assert len(new_jobs) == 2 * len(
        state["generated"]
    )  # only the new versions ran (M's evidence reused)
    # 7. the configured round is used: iteration_limit
    assert state["outcome"]["stop"]["reason"] == "iteration_limit"


# ---------------------------------------------------------------------------- 7. budget exhaustion (campaign D)
def test_step7_budget_exhaustion_stops_the_loop_and_a_negative_gross_parent_is_excluded_from_python(
    gw: dict[str, Any],
) -> None:
    """Seam: the lifecycle of a campaign whose initial (mocked) call spends most of a small AI budget; the provider's
    reported usage is the mock's. A G5-eligible parent with a non-positive gross is excluded from Python
    (techi-allocation-policy/1, rule ``python_parent``) and no AI round can be paid: ``budget_exhausted``."""
    w = gw
    fade = _candidate(family="mean_reversion", hypothesis="A bullish close above the 20-bar high is faded.",
                      entries=[{"side": "sell", "all": list(BREAKOUT_BUY)}], parameter_space=SPACE_E)  # fmt: skip
    body = _body(w, "ws-g budget", max_generated=3, initial_generated=1, max_iterations=1, max_variants_per_round=1,
                 max_backtests=40, max_ai_usd=0.9)  # fmt: skip
    key, _ = _create(w, body)
    model = FakeModel(answer(fade), usage=(20_000, 24_000))  # a full medium-effort answer: 0.56 USD
    state = _drive(w, key, model)
    assert state["status"] == "completed" and model.calls == 1
    [version] = [g["version"] for g in state["generated"]]
    gating, stress = _run(state, version), _run(state, version, "stress")
    assert (
        min(gating["trades"], stress["trades"]) >= qualification.G5_MIN_TRADES
    )  # parent-eligible by sample
    assert max(gating["gross"], stress["gross"]) <= 0
    exploration = state["outcome"]["exploration"]
    assert exploration["policy"] == campaigns.ALLOCATION_POLICY
    [excluded] = exploration["excluded"]
    assert excluded["version"] == version and excluded["rule"] == "python_parent"
    assert "at or below zero" in excluded["reason"]
    assert not (state.get("optimization") or {}).get("cycles")
    stop = state["outcome"]["stop"]
    assert stop["reason"] == "budget_exhausted" and "USD of the AI budget left" in stop["detail"]
    assert not [r for r in state["ai"] if r["kind"] == "improve"]
    with _db(w["client"]).session() as db:
        assert 0.5 < campaigns.ai_spent(db, key) <= 0.9
    assert (
        state["outcome"]["result"] == campaigns.NO_CANDIDATE
        and state["outcome"]["evaluation"] == "complete"
    )

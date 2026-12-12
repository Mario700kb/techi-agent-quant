"""SF2 closure (2026-12-12): the research director, learning-guided mutation, the NATURAL integrated acceptance path
and the release-critical safeguards. Synthetic, non-protected development data; mocked AI only (zero paid calls).

The integrated fixture is for TECHNICAL acceptance only: a deterministic synthetic market with a persistent cyclical
trend lets the unchanged pipeline run Generation -> Screening -> Evolution -> Frozen finalists -> Selection -> Formal
evaluation -> Qualification verdict without any gate, rule or selection seam opened. It is never a financial
qualification."""

from __future__ import annotations

import copy
import json
import math
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import maq_api.evolution as evolution_package
from maq_api.db.models import EvolutionGeneration, EvolutionMember, ResearchEvidence, ResearchJob
from maq_api.evolution import controller, director, operators
from maq_api.factory import research_lab
from maq_api.research import (
    campaigns,
    datasets,
    firewall,
    importer,
    jobs,
    mechanism_memory,
    trial_ledger,
)
from maq_api.services import research_datasets
from research_engine import runner

from . import test_research_campaigns as _rc
from .test_factory_generator import FakeModel, answer
from .test_factory_mtf_campaign import _db, family_setup, snapshot
from .test_research_engine_external import CONTRACT, PROFILE, PROFILE_SHA
from .test_research_factory_integration import _ai
from .test_research_rc2_corrective import _icm
from .test_sf2_pilot_e2e import Store, _body, _drive, _screen_worker, _start, _state, _tick
from .test_sf2_screening import load_worker
from .test_ws_de_generator_v8 import v3_proposal

#: the cyclical trend of the natural fixture: amplitude (price units) and period (M5 bars)
TREND_AMPLITUDE = 150.0
TREND_PERIOD = 2880


def trending(data: bytes, amplitude: float = TREND_AMPLITUDE, period: int = TREND_PERIOD) -> bytes:
    """The synthetic export with a deterministic cyclical trend added to every bar's OHLC (the same shift for the four
    prices of a bar, so each bar stays consistent); the header (interval, server) is unchanged."""
    out, i = [], 0
    for line in data.decode().splitlines():
        if line and line[0].isdigit():
            cols = line.split(",")
            shift = amplitude * math.sin(2 * math.pi * i / period)
            for k in (1, 2, 3, 4):
                cols[k] = f"{float(cols[k]) + shift:.2f}"
            line, i = ",".join(cols), i + 1
        out.append(line)
    return ("\n".join(out) + "\n").encode()


def _setup(
    make_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dev_bytes: bytes
) -> dict[str, Any]:
    client, _m5, m15, data, _ = family_setup(make_client)
    snapshot(client, m15, data, "M15")
    actor = _rc._actor(client)
    store = Store(tmp_path / "store")
    with _db(client).session() as db:
        manifest = datasets.build(
            dev_bytes, source="synthetic", provenance="test", timezone_rule="fixed_+02"
        )
        research_datasets.register(db, actor, manifest)
    (store.root / "datasets" / manifest["sha256"]).write_bytes(dev_bytes)
    store.data["datasets"][manifest["sha256"]] = {"spans": ["xauusd-factory-is"]}
    for scenario in ("base", "combined_stress"):
        doc = runner.build_costs_v2(PROFILE, key="cp-0001", version=1, profile_sha256=PROFILE_SHA, scenario=scenario,
                                    timezone_rule="fixed_+02", contract=CONTRACT)  # fmt: skip
        sha = runner.sha256(doc)
        (store.root / "costs" / sha).write_bytes(doc)
        store.data["costs"][sha] = {"profile": "cp-0001", "scenario": scenario}
    monkeypatch.setattr(research_lab, "PAID_GENERATION_FROM_UI", True)
    monkeypatch.setattr(evolution_package, "LOCAL_EVOLUTION_RELEASED", True)
    return {"client": client, "m15": m15, "actor": actor, "store": store, "dev": manifest["sha256"],
            "ev": importer.EvidenceStore(tmp_path / "evidence")}  # fmt: skip


@pytest.fixture
def natural(make_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    dev = trending(_icm(n=24000, end=datetime(2025, 2, 27, 20, 0, tzinfo=UTC)))
    return _setup(make_client, tmp_path, monkeypatch, dev)


@pytest.fixture
def plain(make_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The pilot's random-walk development data (no trend)."""
    return _setup(
        make_client,
        tmp_path,
        monkeypatch,
        _icm(n=24000, end=datetime(2025, 2, 27, 20, 0, tzinfo=UTC)),
    )


def _members(p: dict[str, Any], key: str) -> list[EvolutionMember]:
    with _db(p["client"]).session() as db:
        rows = list(db.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key)
                               .order_by(EvolutionMember.id)))  # fmt: skip
        db.expunge_all()
        return rows


def _steps(p: dict[str, Any], key: str) -> list[EvolutionGeneration]:
    with _db(p["client"]).session() as db:
        rows = list(db.scalars(select(EvolutionGeneration).where(EvolutionGeneration.campaign_key == key)
                               .order_by(EvolutionGeneration.id)))  # fmt: skip
        db.expunge_all()
        return rows


# =========================================================================== 3. the natural integrated path
def test_the_natural_end_to_end_path_reaches_a_formal_verdict_without_any_seam(
    natural: dict[str, Any],
) -> None:
    """Generation -> Screening -> Evolution -> Frozen finalists -> Selection -> Formal evaluation -> Qualification
    verdict, with the production selection rule and gates unchanged (technical acceptance only; synthetic data)."""
    from maq_api.factory import lifecycle, promotion

    p = natural
    assert (
        controller.selection_passes.__module__ == "maq_api.evolution.controller"
    )  # the real rule, no seam
    key = _start(p, _body(p, generations=3, max_evaluations=36, population=12, finalists=3))
    state = _drive(p, key, rounds=60)
    pop = state["population"]
    assert state["status"] == "completed" and not state.get("ai")  # zero AI requests
    steps = _steps(p, key)
    kinds = [x.kind for x in steps]
    # finalists frozen (with their sha) BEFORE the one selection look, which holds only frozen finalists
    assert kinds.count("finalists") == 1 and kinds.count("selection") == 1
    assert kinds.index("finalists") < kinds.index("selection") == len(kinds) - 1
    frozen = steps[kinds.index("finalists")]
    assert frozen.seed == pop["finalists"]["frozen_sha256"] == controller.hashlib.sha256(
        controller._canonical(frozen.population)).hexdigest()  # fmt: skip
    looks = steps[kinds.index("selection")].population
    assert {x["id"] for x in looks} <= {f["id"] for f in frozen.population}
    # the natural outcome: some finalists pass the pre-registered rule, some do not
    selected = [x for x in looks if x["selected"]]
    assert selected and len(selected) < len(looks)
    for x in looks:
        stress = x["stress"]
        assert x["selected"] == (stress["net"] > 0 and stress["expectancy_r"] > 0
                                 and stress["trades"] >= pop["selection"]["floor"])  # fmt: skip
    with _db(p["client"]).session() as db:
        screens = list(db.scalars(select(ResearchJob).where(ResearchJob.kind == "screen")))
        assert all(
            j.spec["window"]["end"] <= "2025-01-01T00:00:00Z"
            for j in screens
            if j.spec["purpose"] == "search"
        )
        [look] = [j for j in screens if j.spec["purpose"] == "selection"]
        assert look.spec["window"]["start"] == "2025-01-01T00:00:00Z"
    # selection -> formal evaluation: only the selected finalists, through the existing jobs and gates
    registered = [g for g in state["generated"] if g["origin"] == controller.ORIGIN]
    assert len(registered) == len(selected) == len(pop["selection"]["registered"])
    evaluations = state["outcome"]["evaluations"]
    assert state["outcome"]["evaluation"] == "complete"
    verdicts = {
        g["version"]: evaluations[g["version"]]["stages"]["development"]["status"]
        for g in registered
    }
    assert set(verdicts.values()) <= {"pass", "fail"} and verdicts
    rejected = {r["strategy_version"]: r["reasons"] for r in state["outcome"]["rejected"]}
    for v, verdict in verdicts.items():  # every failing version names the failing gate(s)
        if verdict == "fail":
            assert any("G" in reason for reason in rejected[v])
    with _db(p["client"]).session() as db:
        backtests = [j for j in db.scalars(select(ResearchJob).where(ResearchJob.kind == "backtest"))
                     if j.spec["strategy_version"] in verdicts]  # fmt: skip
        assert backtests and all(j.state == "succeeded" for j in backtests)
        assert all(
            j.spec["window"]["start"] < "2025-01-01T00:00:00Z" for j in backtests
        )  # the full dev window
        # the trial accounting includes every screened hypothesis and every execution (conservative DSR)
        members = list(
            db.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key))
        )
        acct = trial_ledger.accounting(db, {}, set())
        assert acct["components"]["evolution_screened_hypotheses"] == len(members)
        assert acct["components"]["evolution_executions"] == len(members) + len(looks)
        assert acct["n_sel"] >= len(members) and acct["n_raw"] >= len(members) + len(looks)
        # screening is never evidence: only the registered finalists' formal runs are
        evidence = set(db.scalars(select(ResearchEvidence.strategy_version)))
        assert evidence <= set(verdicts) and evidence
        # missing independent validation prevents promotion; research never moves a lifecycle state
        for v in verdicts:
            with pytest.raises(promotion.PromotionError) as refused:
                promotion._require_validation(db, v)
            assert refused.value.code == "validation_missing"
            assert lifecycle.lifecycle_state(v, db) not in (
                "paper_eligible",
                "paper_active",
                "demo_eligible",
            )
    # no feedback: ticking the finished campaign again creates no member, no generation and no look
    before = (len(_members(p, key)), len(steps))
    for _ in range(3):
        _tick(p, key)
        _screen_worker(p)
    assert (len(_members(p, key)), len(_steps(p, key))) == before
    assert max(m.generation for m in _members(p, key)) <= pop["stop"]["generation"]


def test_selection_outcomes_never_reach_the_search(
    natural: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever the selection look returns, the search (members, generations, survivors, history) is identical."""
    p = natural
    seen: dict[str, Any] = {}
    real = controller._finish_selection

    def spy(*args: Any, **kwargs: Any) -> Any:
        content = args[2]
        seen["population"] = copy.deepcopy(
            {k: content["population"][k] for k in ("survivors", "history", "generation", "ledger")}
        )
        return real(*args, **kwargs)

    monkeypatch.setattr(controller, "_finish_selection", spy)
    key = _start(p, _body(p, generations=2, max_evaluations=24, population=12, finalists=3))
    state = _drive(p, key, rounds=60)
    pop = state["population"]
    assert {k: pop[k] for k in ("survivors", "history", "generation")} == \
        {k: seen["population"][k] for k in ("survivors", "history", "generation")}  # fmt: skip
    counters = pop["ledger"]["counters"]
    before = seen["population"]["ledger"]["counters"]
    assert {k: counters[k] for k in ("generated", "screened", "screen_errors", "mutations", "crossovers")} == \
        {k: before[k] for k in ("generated", "screened", "screen_errors", "mutations", "crossovers")}  # fmt: skip


# =========================================================================== 1. the research director
def test_director_settings_are_bounded_and_ai_rounds_never_run_in_local_mode() -> None:
    assert director.validate(None, "local", None) is None
    assert director.validate({}, "local", None) == director.DEFAULTS
    for bad in (
        {"every": 0},
        {"ai_rounds": 5},
        {"candidates": 11},
        {"every": 1.5},
        {"every": True},
        {"x": 1},
        [],
    ):
        with pytest.raises(director.DirectorRefused):
            director.validate(bad, "hybrid_evolution", None)
    with pytest.raises(
        director.DirectorRefused, match="local algorithmic research makes no AI call"
    ):
        director.validate({"ai_rounds": 1}, "local", None)
    with pytest.raises(director.DirectorRefused, match="techi-generator/8"):
        director.validate({"ai_rounds": 1}, "hybrid_evolution", "techi-generator/7")
    assert (
        director.validate({"ai_rounds": 2}, "hybrid_evolution", "techi-generator/8")["ai_rounds"]
        == 2
    )


def _member(fam: str, gen: int, net: float | None, niche: str = "n") -> dict[str, Any]:
    return {"family": fam, "niche": f"{fam}:{niche}", "generation": gen, "feasible": net is not None,
            "objectives": {"stress_net": net if net is not None else -1e18, "expectancy_r": 0.1},
            "diagnostics": {"trades": 50}}  # fmt: skip


def test_the_director_diagnoses_stagnation_and_low_diversity_and_directs_to_other_families() -> (
    None
):
    families = ["breakout", "mean_reversion", "momentum", "pullback", "trend_following"]
    members = [_member("breakout", g, 10.0 * g) for g in range(3) for _ in range(6)]
    members += [_member("momentum", 0, None)]
    flat = {"best_stress_net": 5.0, "best_expectancy_r": 0.1, "front_size": 2}
    out = director.analyse(members, [flat, flat, flat], families, 2)
    d = out["diagnosis"]
    assert d["stagnation"] and d["low_diversity"] and d["dominant_family"] == "breakout"
    assert [x["family"] for x in out["directions"]] == [
        "mean_reversion",
        "pullback",
        "trend_following",
    ]
    assert all(x["reason"] == "untried" for x in out["directions"])
    assert (
        out["families"]["momentum"]["feasible"] == 0
        and out["families"]["breakout"]["best_stress_net"] == 20.0
    )
    weights = director.family_weights(out["directions"], families)
    assert weights["breakout"] == 1.0 and max(weights.values()) == director.FAMILY_BOOST
    block = director.block(out, 4)
    firewall.check({"intelligence": {"format": campaigns.INTELLIGENCE_FORMAT, "evolution_direction": block}},
                   "generator")  # fmt: skip
    text = json.dumps(block)
    assert "selection" not in text and "2025" not in text and "finalist" not in text
    # a healthy, improving, diverse population needs no direction
    diverse = [_member(f, 1, 5.0) for f in families]
    rising = [
        {"best_stress_net": float(i), "best_expectancy_r": 0.1, "front_size": 2} for i in range(4)
    ]
    assert director.analyse(diverse, rising, families, 1)["directions"] == []


def test_local_research_with_the_director_steers_the_draws_and_makes_no_ai_call(plain: dict[str, Any],
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    import maq_api.evolution.director as dr_module

    p = plain
    real = dr_module.analyse
    monkeypatch.setattr(dr_module, "analyse", lambda *a, **k: {**real(*a, **k), "directions": [
        {"family": "mean_reversion", "reason": "under_explored", "members": 0}]})  # fmt: skip
    key = _start(p, _body(p, generations=3, max_evaluations=36, director={"every": 1}))
    state = _drive(p, key)
    assert state["status"] in campaigns.TERMINAL and not state.get(
        "ai"
    )  # zero AI requests in local mode
    rounds = state["population"]["director"]["rounds"]
    assert rounds and all(r["ai"] == "not_configured" and "request" not in r for r in rounds)
    assert [r["after_generation"] for r in rounds] == list(range(len(rounds)))
    stop = state["population"]["stop"]["generation"]
    assert all(r["after_generation"] < stop for r in rounds)  # never after the finalist freeze
    hist = {h["generation"]: h for h in state["population"]["history"]}
    after = hist[rounds[0]["after_generation"] + 1][
        "draws"
    ]  # the next generation drew with the preference
    assert (
        after["director_round"] == 1 and after["weights"]["mean_reversion"] == director.FAMILY_BOOST
    )
    assert all(
        w >= 1.0 for w in after["weights"].values()
    )  # a preference only: every family stays possible
    assert hist[0]["draws"]["weights"] is None  # generation 0: the plain grammar draw


def test_a_hybrid_director_round_asks_the_mocked_ai_once_and_seeds_the_next_generation(
    plain: dict[str, Any],
) -> None:
    p = plain
    key = _start(p, _body(p, "hybrid_evolution", generations=3, max_evaluations=40,
                          director={"every": 1, "ai_rounds": 1, "candidates": 2}))  # fmt: skip
    seeds = answer(v3_proposal(), v3_proposal(indicators=["atr14", "adx14", "ema20"], entries=[
        {"side": "buy", "all": [{"op": "gt", "left": "adx14", "right": 25},
                                {"op": "gt", "left": "close", "right": "ema20"}]}],
        exits={"stop_loss_atr": 1.5, "take_profit_atr": 2.0, "max_bars": 12}))  # fmt: skip
    directed_answer = answer(v3_proposal(entries=[{"side": "sell", "all": [
        {"op": "gt", "left": "close", "right": "bb20_upper"}, {"op": "gt", "left": "zscore20", "right": 1.5}]}],
        indicators=["atr14", "bb20_upper", "bb20_mid", "zscore20"],
        exits={"stop_loss_atr": 1.5, "take_profit_atr": 2.0, "max_bars": 12}))  # fmt: skip
    model = FakeModel(
        seeds, directed_answer, directed_answer
    )  # a third answer is never asked for (ai_rounds 1)
    # force a direction (the population is small): the analysis is otherwise unchanged
    real = director.analyse

    def directed(*args: Any, **kwargs: Any) -> dict[str, Any]:
        out = real(*args, **kwargs)
        if not out["directions"]:
            out["directions"] = [
                {"family": "mean_reversion", "reason": "under_explored", "members": 0}
            ]
        return out

    import maq_api.evolution.director as dr_module

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dr_module, "analyse", directed)
        state = _drive(p, key, model)
    reqs = {r["kind"]: r for r in state["ai"]}
    assert set(reqs) == {"generate", campaigns.DIRECTOR_KIND}
    assert model.calls == 2  # the seeds and ONE director round (ai_rounds 1); never more
    direct = reqs[campaigns.DIRECTOR_KIND]
    assert direct["status"] == "done", direct.get("error")
    assert (
        direct["status"] == "done"
        and direct["versions"] == []
        and direct["accepted_candidates"] >= 1
    )
    block = direct["intelligence"]["evolution_direction"]
    assert block["format"] == director.DIRECTION_FORMAT and block["partition"] == "search"
    _system, prompt = model.prompts[1]
    assert "EVOLUTION_DIRECTION (" in prompt and "2025" not in json.dumps(block)
    # the director's candidates seed the evolution; they are never generated versions of the campaign
    origins = {m.origin for m in _members(p, key)}
    assert "director_seed" in origins
    children = {r.get("child") for r in state["ai"]}
    assert all(g.get("factory_campaign") != direct["child"] for g in state.get("generated") or [])
    assert direct["child"] in children
    rounds = state["population"]["director"]["rounds"]
    assert [r["ai"] for r in rounds].count("queued") == 1 and rounds[0]["seeded"] >= 1
    assert all(r["ai"] in ("queued", "round_limit", "not_needed") for r in rounds)


def test_a_director_round_never_waits_for_a_closed_ai_generation(plain: dict[str, Any],
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    p = plain
    key = _start(p, _body(p, "hybrid_evolution", generations=3, max_evaluations=40,
                          director={"every": 1, "ai_rounds": 1, "candidates": 2}))  # fmt: skip
    model = FakeModel(answer(v3_proposal()))
    _tick(p, key)
    _ai(p, key, model)  # the seeds
    monkeypatch.setattr(
        campaigns, "generation_status", lambda: (False, "paid generation closed (test)")
    )
    import maq_api.evolution.director as dr_module

    real = dr_module.analyse
    monkeypatch.setattr(dr_module, "analyse", lambda *a, **k: {**real(*a, **k), "directions": [
        {"family": "momentum", "reason": "under_explored", "members": 0}]})  # fmt: skip
    state = _drive(p, key)
    assert state["status"] in campaigns.TERMINAL and model.calls == 1
    assert all(
        r["kind"] != campaigns.DIRECTOR_KIND for r in state["ai"]
    )  # never queued while closed
    assert {r["ai"] for r in state["population"]["director"]["rounds"]} <= {"unavailable"}


def test_a_failed_director_request_is_optional_and_never_makes_the_evaluation_incomplete() -> None:
    assert (
        campaigns.DIRECTOR_KIND in campaigns.OPTIONAL_AI_KINDS
        and "generate" not in campaigns.OPTIONAL_AI_KINDS
    )
    content = {"ai": [{"id": "a", "kind": campaigns.DIRECTOR_KIND, "status": "failed"}],
               "population": {"director": {"rounds": [{"request": "a", "ai": "queued"}]}}}  # fmt: skip
    assert controller._director_wait(content, True, datetime(2026, 12, 12, tzinfo=UTC)) == (
        False,
        False,
    )
    pending = {"ai": [{"id": "b", "kind": campaigns.DIRECTOR_KIND, "status": "pending"}],
               "population": {"director": {"rounds": [{"request": "b", "ai": "queued"}]}}}  # fmt: skip
    assert controller._director_wait(
        copy.deepcopy(pending), True, datetime(2026, 12, 12, tzinfo=UTC)
    ) == (True, False)
    closed = controller._director_wait(pending, False, datetime(2026, 12, 12, tzinfo=UTC))
    assert closed == (False, True) and pending["ai"][0]["status"] == "refused"


# =========================================================================== 2. learning-guided mutation
def test_operator_weights_are_bounded_and_the_unweighted_draw_is_unchanged() -> None:
    n = len(operators.OPERATORS)
    uniform = operators.learned_weights(0.0)
    assert all(abs(v - 1 / n) < 1e-6 for v in uniform.values())
    strong = operators.learned_weights(0.75)
    assert all(
        operators.MIN_SHARE / n - 1e-6 <= v <= operators.MAX_SHARE / n + 1e-6
        for v in strong.values()
    )
    assert (
        strong["point"] < 1 / n < strong["add_condition"] and abs(sum(strong.values()) - 1) < 1e-6
    )
    extreme = operators.bounded_weights({"point": 1000.0})
    assert max(extreme.values()) <= operators.MAX_SHARE / n + 1e-6 and min(extreme.values()) > 0
    for bad in ({"nope": 1.0}, {"point": -1.0}, {"point": True}):
        with pytest.raises(ValueError):
            operators.bounded_weights(bad)  # type: ignore[arg-type]
    # without weights the operator draw is the original one (reproducible campaigns keep their members)
    for seed in range(20):
        a, b = random.Random(seed), random.Random(seed)
        assert operators.OPERATORS.index(a.choice(operators.OPERATORS)) == operators.OPERATORS.index(
            b.choice(operators.OPERATORS))  # fmt: skip
    from maq_api.evolution import grammar

    g = controller._grammar({"generation": {}}, _spec_m15())
    parent = grammar.sample(grammar.rng_for("p", 1), g)
    same = [operators.mutate_with_name(grammar.rng_for("s", i), parent, g) for i in range(10)]
    again = [operators.mutate_with_name(grammar.rng_for("s", i), parent, g) for i in range(10)]
    assert same == again
    weighted = [
        operators.mutate_with_name(grammar.rng_for("s", i), parent, g, strong) for i in range(10)
    ]
    assert weighted == [
        operators.mutate_with_name(grammar.rng_for("s", i), parent, g, strong) for i in range(10)
    ]


def _spec_m15() -> dict[str, Any]:
    from .test_sf2_grammar import template

    return dict(template("M15"))


def test_learning_priors_are_bounded_reproducible_and_fail_closed(plain: dict[str, Any],
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.evolution import grammar

    p = plain
    tpl_spec = _spec_m15()
    g = controller._grammar({"generation": {}}, tpl_spec)
    with _db(p["client"]).session() as db:
        none = controller.learning_priors(
            db, "rc-x", {"generation": {}}, p["m15"], tpl_spec, g, "s"
        )
    assert none["status"] == "no_memory" and none["family_weights"] is None
    # a memory in which one mechanism was tried repeatedly without success
    fam = controller._families(g)[0]
    probe = grammar.sample(
        grammar.rng_for(grammar.grammar_sha256(g), "learning", fam, 0), g, family=fam
    )
    spec, _ = grammar.to_spec(tpl_spec, probe, g, strategy_id="SF-EVO-PROBE")
    obs = [{"version": f"v{i}", "campaign": f"rc-{i}", "span_class": "D", "spec": spec, "timeframe": "M15",
            "trades": 120, "gross": -10.0, "net": -20.0, "stress_net": -30.0, "random_median_net": 0.0}
           for i in range(6)]  # fmt: skip
    obs.append(
        {**obs[0], "version": "vx", "span_class": "V"}
    )  # validation data: excluded (dataset isolation)
    memory = mechanism_memory.build(obs, {"timeframe": "M15"})
    assert memory["excluded"] and memory["tries"] == 6
    monkeypatch.setattr(campaigns, "earlier_memory", lambda *a, **k: ({}, {}, memory, {}))
    with _db(p["client"]).session() as db:
        first = controller.learning_priors(
            db, "rc-x", {"generation": {}}, p["m15"], tpl_spec, g, "s"
        )
        second = controller.learning_priors(
            db, "rc-x", {"generation": {}}, p["m15"], tpl_spec, g, "s"
        )
    assert (
        first == second
        and first["status"] == "applied"
        and first["memory_id"] == memory["memory_id"]
    )
    weights = first["family_weights"]
    assert weights[fam] < 1.0 and all(
        controller.LEARNING_FLOOR <= w <= 1.0 for w in weights.values()
    )
    assert set(weights) == set(controller._families(g))  # every family stays possible

    def refused(*a: Any, **k: Any) -> Any:
        raise firewall.FirewallRefused("forbidden_key", "test")

    monkeypatch.setattr(campaigns, "earlier_memory", refused)
    with _db(p["client"]).session() as db:
        out = controller.learning_priors(db, "rc-x", {"generation": {}}, p["m15"], tpl_spec, g, "s")
    assert out["status"] == "refused" and out["family_weights"] is None


def test_a_learning_campaign_applies_frozen_priors_reproducibly(plain: dict[str, Any],
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.evolution import grammar

    p = plain
    tpl_spec = _spec_m15()
    g = controller._grammar({"generation": {}}, tpl_spec)
    fam = controller._families(g)[0]
    probe = grammar.sample(
        grammar.rng_for(grammar.grammar_sha256(g), "learning", fam, 0), g, family=fam
    )
    spec, _ = grammar.to_spec(tpl_spec, probe, g, strategy_id="SF-EVO-PROBE")
    memory = mechanism_memory.build([{"version": f"v{i}", "campaign": f"rc-{i}", "span_class": "D", "spec": spec,
                                      "timeframe": "M15", "trades": 120, "gross": -10.0, "net": -20.0,
                                      "stress_net": -30.0, "random_median_net": 0.0} for i in range(6)],
                                    {"timeframe": "M15"})  # fmt: skip
    monkeypatch.setattr(campaigns, "earlier_memory", lambda *a, **k: ({}, {}, memory, {}))
    keys = [_start(p, {**_body(p, generations=2, max_evaluations=24, learning=True), "name": f"learn {i}"})
            for i in range(2)]  # fmt: skip
    states = [_drive(p, k) for k in keys]
    for st in states:
        pop = st["population"]
        assert (
            pop["learning"]["status"] == "applied"
            and pop["learning"]["memory_id"] == memory["memory_id"]
        )
        assert not st.get("ai")
        draws = [h["draws"] for h in pop["history"] if h.get("draws")]
        assert draws and all(d["learning"] == memory["memory_id"] and d["weights"] for d in draws)
        if pop.get("selection"):
            assert (
                pop["selection"]["historical_learning"] is True
            )  # the look records that learning steered it
    a, b = (_members(p, k) for k in keys)
    # the priors are a function of the memory and the grammar only (never of the campaign or the clock)
    learned = [st["population"]["learning"] for st in states]
    assert (
        learned[0]["family_weights"] == learned[1]["family_weights"]
        and learned[0]["family_weights"][fam] < 1.0
    )
    assert len({m.member_key for m in a}) == len(a) and len({m.member_key for m in b}) == len(b)


# =========================================================================== 4. release-critical safeguards
def test_accounting_across_restart_resume_and_a_crashed_tick_never_double_counts(
    plain: dict[str, Any],
) -> None:
    p = plain
    key = _start(p, _body(p, generations=3, max_evaluations=36))
    _tick(p, key)
    _tick(p, key)  # generation 0 submitted
    _screen_worker(p)
    # a crashed tick: the step ran (members inserted) and the transaction rolled back (nothing kept)
    with _db(p["client"]).session() as db:
        _, content = campaigns.latest(db, key)
        controller.step(db, key, content, store=p["store"], now=datetime.now(UTC), actor=None)
        assert (
            db.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key)).first()
            is not None
        )
        db.rollback()
    assert _members(p, key) == []
    with _db(p["client"]).session() as db:  # pause / resume across the collection
        campaigns.act(db, p["actor"], key, "pause")
    _tick(p, key)
    assert _members(p, key) == []
    with _db(p["client"]).session() as db:
        campaigns.act(db, p["actor"], key, "resume")
    _tick(p, key)
    _tick(p, key)  # a repeated tick after the collection changes nothing it already counted
    state = _drive(p, key)
    members = _members(p, key)
    counters = state["population"]["ledger"]["counters"]
    assert (
        counters["screened"] + counters["screen_errors"]
        == len(members)
        == len({m.member_key for m in members})
    )
    with _db(p["client"]).session() as db:
        assert controller.global_burden(db) == len(members)


def test_a_hypothesis_screened_again_by_another_campaign_is_one_hypothesis_but_two_executions(
    plain: dict[str, Any],
) -> None:
    p = plain
    body = _body(p, generations=1, max_evaluations=20, population=10)
    k1 = _start(p, body)
    k2 = _start(
        p, {**body, "name": "same seed again"}
    )  # another campaign: dedup never crosses campaigns
    for k in (k1, k2):
        _drive(p, k)
    a, b = {m.member_key for m in _members(p, k1)}, {m.member_key for m in _members(p, k2)}
    with _db(p["client"]).session() as db:
        acct = trial_ledger.accounting(db, {}, set())
        looks = sum(len(x.population) for x in db.scalars(select(EvolutionGeneration)
                                                          .where(EvolutionGeneration.kind == "selection")))  # fmt: skip
    assert acct["components"]["evolution_screened_hypotheses"] == len(a | b)
    assert acct["components"]["evolution_executions"] == len(a) + len(b) + looks >= len(a | b)


def test_a_crashed_screening_worker_is_recovered_by_the_lease_and_the_evolution_waits(
    plain: dict[str, Any],
) -> None:
    p = plain
    key = _start(p, _body(p, generations=2, max_evaluations=24))
    _tick(p, key)
    _tick(p, key)
    with _db(p["client"]).session() as db:
        leased = jobs.lease(db, "crashed-worker", kinds=("screen",))
        assert leased is not None
        job_id = leased.id
    _tick(p, key)
    assert _state(p, key)["population"]["pending"]  # the evolution waits for the leased job
    with _db(p["client"]).session() as db:
        later = datetime.now(UTC) + jobs.LEASE + timedelta(minutes=1)
        again = jobs.lease(db, "recovering-worker", kinds=("screen",), now=later)
        assert again is not None and again.id == job_id and again.lease_owner == "recovering-worker"
        db.rollback()


def test_resource_pressure_pauses_screening_and_it_resumes_when_the_host_has_room(
    tmp_path: Path,
) -> None:
    worker = load_worker()
    calls: list[str] = []

    class Session:
        def __enter__(self) -> Session:
            return self

        def __exit__(self, *a: Any) -> None:
            return None

    class Database:
        def session(self) -> Session:
            return Session()

    def fake_lease(session: Any, name: str, *, kinds: tuple[str, ...]) -> Any:
        calls.append(kinds[0])
        return None

    original = worker.jobs.lease
    worker.jobs.lease = fake_lease
    try:
        args = (Database(), tmp_path, "w", "img", None, tmp_path, None, None)
        assert worker.run_one(*args, resources=lambda: False) is False
        assert calls == [
            "backtest"
        ]  # under pressure: backtests only, the screening queue is not leased
        assert worker.run_one(*args, resources=lambda: True) is False
        assert calls == ["backtest", "backtest", "screen"]  # room again: screening resumes
    finally:
        worker.jobs.lease = original


def test_the_feature_flag_gates_evolution_and_ai_campaigns_are_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    import maq_api.evolution as package

    fresh = importlib.reload(package)
    assert fresh.LOCAL_EVOLUTION_RELEASED is True  # released 2026-12-12 (operator authorization, reviewed change)
    monkeypatch.setattr(package, "LOCAL_EVOLUTION_RELEASED", False)  # the gate still refuses when it is lowered
    with pytest.raises(controller.EvolutionRefused, match="not released"):
        controller.validate_config({"research_mode": "local", "templates": ["t"]})
    assert (
        controller.validate_config({"templates": ["t"]}) is None
    )  # AI research: no evolution settings
    assert controller.step(None, "k", {"generation": {}}, store=None, now=datetime.now(UTC),  # type: ignore[arg-type]
                           actor=None) == {"changed": False, "pending": False, "events": []}  # fmt: skip
    from maq_core import safety

    assert (safety.BROKER_WRITES_LOCKED, safety.MANUAL_DEMO_WRITES_ENABLED, safety.AUTO_DEMO_WRITES_ENABLED) == \
        (True, False, False)  # fmt: skip
    _ = TestClient


# =========================================================================== data readiness closure (2026-12-12)
def test_screening_uses_the_campaigns_recorded_evaluation_gap_policy(plain: dict[str, Any]) -> None:
    """rc-0039 finding: new campaigns record evaluation.gap_policy source_minutes/1 (WA-1 design R) but the screens ran
    with the legacy policy (the controller read a key that does not exist). Screening and the formal evaluation of the
    finalists now share one methodology."""
    p = plain
    key = _start(p, _body(p, generations=1, max_evaluations=20, population=10))
    state = _state(p, key)
    assert campaigns.gap_policy(state) == jobs.GAP_POLICY_CURRENT
    _tick(p, key)
    _tick(p, key)
    assert _state(p, key)["population"]["gap_policy"] == jobs.GAP_POLICY_CURRENT
    with _db(p["client"]).session() as db:
        screens = list(db.scalars(select(ResearchJob).where(ResearchJob.kind == "screen")))
    assert screens and all(j.spec.get("gap_policy") == jobs.GAP_POLICY_CURRENT for j in screens)
    legacy = {**state, "evaluation": None}
    assert controller._gap_policy(legacy) is None  # a campaign recorded before keeps the legacy semantics


def test_the_campaign_list_trial_counts_refresh_when_only_screening_rows_change(plain: dict[str, Any]) -> None:
    p = plain
    with _db(p["client"]).session() as db:
        before = campaigns.trial_view_memo(db)
    key = _start(p, _body(p, generations=1, max_evaluations=20, population=10))
    _tick(p, key)
    _tick(p, key)
    _screen_worker(p)
    _tick(p, key)  # members collected: only evolution rows changed among the ledger's inputs
    members = len(_members(p, key))
    assert members > 0
    with _db(p["client"]).session() as db:
        after = campaigns.trial_view_memo(db)
        fresh = campaigns.trial_view(db)
    assert after == fresh and after["n_sel"] >= before["n_sel"] + members


def test_the_campaign_list_reports_independent_validation_availability(plain: dict[str, Any]) -> None:
    from maq_api.routes import research as routes

    view = routes.validation_availability()
    assert view["available"] is True and view["validation_spans"] == ["xauusd-histdata-v-candidate"]
    assert "xauusd-histdata-v-candidate" not in view["reserved_spans"]  # stage 2, 2026-12-12
    body = plain["client"].get("/api/v1/research/campaigns").json()
    assert body["validation"]["available"] is True

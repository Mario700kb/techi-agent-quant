"""OD-64: idea -> edge -> strategy -> backtest -> validation -> PAPER challenger, in ONE chain through the real services.

Synthetic bars only: a market where the price goes on after a new 20-hour high (planted), and one where nothing follows. Nothing here says
anything about a real market. No rule, gate or lock is replaced. ``BREAK`` marks a place where two steps are NOT connected in the code: the
assertion beside it states what exists today, so that a later connection has to change this file.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import Base, FactoryStrategyVersion, ResearchEvidence
from maq_api.factory import candidates, holdout, lifecycle, manager, mt5_export, promotion, registry
from maq_api.research import (
    campaigns,
    datasets,
    exploratory_paper,
    importer,
    knowledge,
    qualification,
)
from maq_api.services import config_versions as cv
from maq_api.services import research_datasets
from maq_api.services import research_experiments as exps
from maq_api.services import research_hypotheses as hyp
from maq_core import safety
from research_engine import engine, factors, runner

from . import test_research_campaigns as _rc
from .test_research_campaigns import _ctx, _drive, _spec, _start
from .test_research_engine_external import CONTRACT, costs_v2, thirdparty_bytes
from .test_research_launcher import ROOT, load

lab = _rc.lab  # the staged store, the cost documents and the operator of the campaign tests

LIFT = 1.2  # dollars that the bar after a new high gains in the planted market (the walk moves up to 2 dollars an hour)
FACTOR = "F02_new_high"  # the judging code takes its bootstrap seed from the two digits
STUDY = {"criteria": "PROMISING_EXPLORATORY in 2018 and in 2020, then G1, G2, G3 and G5 at both costs", "trial_budget": 1,
         "stop_rule": "no variant after a NO-GO"}  # fmt: skip


# ------------------------------------------------------------------------------------------------ the synthetic world
def market(year: int, lift: float, n: int) -> bytes:
    """H1 bars of the shared random walk; the bar after a close above the last 20 highs gains ``lift`` more."""
    lines = (
        thirdparty_bytes(datetime(year, 1, 8, tzinfo=UTC), n=n, minutes=60, seed=year)
        .decode()
        .replace("PERIOD_M60", "PERIOD_H1")
        .splitlines()
    )
    first = next(k for k, x in enumerate(lines) if x.startswith("time,")) + 1
    highs: list[float] = []
    shift, follows = 0.0, False
    for k in range(first, len(lines)):
        cells = lines[k].split(",")
        o, h, lo, c = (float(x) + shift for x in cells[1:5])
        if follows:
            shift, h, c = shift + lift, h + lift, c + lift
        follows = len(highs) >= 20 and round(c, 2) > max(highs[-20:])
        highs.append(round(h, 2))
        cells[1:5] = [f"{x:.2f}" for x in (o, h, lo, c)]
        lines[k] = ",".join(cells)
    return ("\n".join(lines) + "\n").encode()


def edge(lift: float, side: int) -> str:
    """The class the frozen FS-1 decision gives the idea on two periods, after the costs of the campaign's own cost documents."""
    costs = {
        s: runner.load_costs_v2(costs_v2(s)).engine_costs() for s in ("base", "combined_stress")
    }
    model = {s: factors.CostModel(lambda bar, c=c: engine.bar_spread(bar, c), c.slippage, c.commission_per_lot / CONTRACT["contract_size"])
             for s, c in costs.items()}  # fmt: skip
    rows = {}
    for year in (2018, 2020):
        bars = runner.third_party_bars(
            mt5_export.parse(market(year, lift, 5200), formats=(mt5_export.FORMAT_THIRD_PARTY,))
        )
        events = [
            (i, side)
            for i in range(20, len(bars))
            if bars[i].close > max(b.high for b in bars[i - 20 : i])
        ]
        rows[str(year)] = [
            factors.evaluate(
                factors.view(bars),
                FACTOR,
                events,
                1,
                0,
                len(bars),
                model,
                factors.PROTOCOL_DEFAULTS,
            )
        ]
    return str(factors.classify(rows, factors.PROTOCOL_DEFAULTS)["factors"][FACTOR]["class"])


def rules(name: str, side: str) -> dict[str, Any]:
    """The measured idea as a strategy: enter after a close above the last 20 highs, leave one bar later."""
    return {**_spec(name), "timeframe": "H1", "type": "breakout",
            "indicators": {"atr14": {"kind": "atr", "period": 14},
                           "hh20": {"kind": "highest", "period": 20, "source": "high", "exclude_current": True}},
            "entries": [{"side": side, "all": [{"op": "gt", "left": "close", "right": "hh20"}]}],
            "exits": {"atr": "atr14", "stop_loss_atr": 3.0, "max_bars": 1}}  # fmt: skip


def idea(title: str) -> dict[str, Any]:
    return {"title": title, "mechanism": "Orders wait above an old high.", "falsification": "The next hour gives less than its costs.", "source": "operator",
            "prediction": {"metric": "summary.expectancy", "direction": "at_least", "size": 0.0}, "study": STUDY}  # fmt: skip


def status(db: Any, actor: str, key: str, to: str, **more: Any) -> dict[str, Any]:
    kw = {
        "reason": "synthetic test",
        "evidence_refs": [],
        "base_version": cv.latest_version(db, hyp.KIND, key),
        **more,
    }
    return dict(hyp.change_status(db, actor, key, status=to, **kw)["content"])


def rows_of(db: Any) -> dict[str, int]:
    return {
        t.name: int(db.scalar(select(func.count()).select_from(t)) or 0)
        for t in Base.metadata.sorted_tables
    }


@pytest.fixture(autouse=True)
def nothing_is_unlocked() -> Iterator[None]:
    """Research moves no lock, no gate and no release constant."""

    def now() -> tuple[Any, ...]:
        return (safety.BROKER_WRITES_LOCKED, safety.MANUAL_DEMO_WRITES_ENABLED, safety.AUTO_DEMO_WRITES_ENABLED, exploratory_paper.EXPLORATORY_PAPER_RELEASED,
                qualification.G5_MIN_TRADES, repr(qualification.POLICY), knowledge.CLOSED)  # fmt: skip

    before = now()
    assert before[:5] == (True, False, False, False, 100)
    yield
    assert now() == before


def test_only_the_planted_edge_is_found() -> None:
    assert edge(LIFT, 1) == "PROMISING_EXPLORATORY"
    assert edge(0.0, 1) in ("REJECTED", "INCONCLUSIVE")  # the same idea where nothing follows
    assert edge(LIFT, -1) == "REJECTED"  # the opposite idea where the effect is


# ------------------------------------------------------------------------------------------------ steps 1 to 4
def chain(client: TestClient, lab: dict[str, Any], label: str) -> dict[str, Any]:
    """Two ideas, measured, written as strategies and run by a real campaign. ``goes on`` has the planted edge, ``turns back`` has none."""
    actor, side = lab["actor"], {"goes on": "buy", "turns back": "sell"}
    with _ctx(client).database.session() as db:
        # 1. the ideas, with their criteria and their budget of trials, before any strategy exists for them
        known = db.scalar(select(func.count()).select_from(FactoryStrategyVersion))
        keys = {name: hyp.create(db, actor, idea(name))["key"] for name in side}
        assert all(
            h["content"]["applies_to"] == [] and h["content"]["study"] == STUDY
            for h in hyp.listing(db)
        )
        with pytest.raises(cv.VersionError, match="a test needs"):
            status(db, actor, keys["goes on"], "under_test")
        # 2. the edge. BREAK: no service keeps this measurement for a free idea (only the frozen catalog has a study record) and a hypothesis
        # cannot cite it (``evidence_refs`` are records of a strategy version), so an idea without an edge ends as "retired", never "rejected"
        found = {name: edge(LIFT, 1 if s == "buy" else -1) for name, s in side.items()}
        assert found == {"goes on": "PROMISING_EXPLORATORY", "turns back": "REJECTED"}
        nowhere = hyp.create(db, actor, idea("where nothing follows"))["key"]
        with pytest.raises(cv.VersionError, match="a test needs"):
            status(db, actor, nowhere, "rejected")
        assert status(db, actor, nowhere, "retired")["applies_to"] == []
        assert db.scalar(select(func.count()).select_from(FactoryStrategyVersion)) == known
        # 3. the strategies. BREAK: nothing asks for the edge; "turns back" can be registered and tested too, and here it is, to have a loser
        versions = {
            name: registry.register_spec(db, rules(f"SF-FLOW-{s.upper()}", s), "test", actor)[0].id
            for name, s in side.items()
        }
        for name, version in versions.items():
            moved = status(db, actor, keys[name], "under_test", applies_to=[version])
            assert moved["applies_to"] == [version] and moved["study"] == STUDY
        for stage, year in (
            ("dev", 2024),
            ("rob", 2019),
        ):  # other periods than those of the measurement
            raw = market(year, LIFT, 4200)
            manifest = datasets.build(
                raw, source="synthetic", provenance="test", timezone_rule="fixed_utc"
            )
            research_datasets.register(db, actor, manifest)
            lab[stage] = manifest["sha256"]
            (lab["store"].root / "datasets" / lab[stage]).write_bytes(raw)
        before = campaigns.trial_view(db)
        tables = rows_of(db)
    # 4. the campaign plans, the research engine runs, the importer stores
    lab["versions"] = list(versions.values())
    state = _drive(client, lab, _start(client, lab), authorization=label)
    assert state["status"] == "completed" and state["outcome"]["evaluation"] == "complete"
    good, bad = versions.values()
    stages = {
        v: {s: x["status"] for s, x in e["stages"].items()}
        for v, e in state["outcome"]["evaluations"].items()
    }
    assert stages == {
        good: {"development": "pass", "robustness": "pass"},
        bad: {"development": "fail"},
    }
    with _ctx(client).database.session() as db:
        evidence = list(db.scalars(select(ResearchEvidence)))
        assert len(evidence) == 6 and {e.strategy_version for e in evidence} == {good, bad}
        assert {e.dataset_sha256 for e in evidence} == {lab["dev"], lab["rob"]} and {
            e.data_authorization for e in evidence
        } == {label}
        assert (
            not any(e.promotion_eligible for e in evidence)
            and importer.verify_store(db, lab["ev"])["problems"] == []
        )
        [experiment] = exps.listing(
            db
        )  # every run is written down with its kind, whatever the data are
        assert sorted(t["kind"] for t in experiment["content"]["trials"]) == [
            "correlated",
            "independent_hypothesis",
            *["stress_scenario"] * 3,
            "variant",
        ]
        after = campaigns.trial_view(db)
        # nobody may pick a tested version for an idea afterwards
        late = hyp.create(db, actor, {k: v for k, v in idea("late").items() if k != "study"})["key"]
        with pytest.raises(cv.VersionError, match="already has a result"):
            status(db, actor, late, "under_test", applies_to=[good])
        with pytest.raises(cv.VersionError, match="already has a result"):
            hyp.create(db, actor, {**idea("later"), "applies_to": [good]})
        # BREAK: the campaign writes no answer into the ideas; the operator does
        assert {cv.get_version(db, hyp.KIND, k, 2).content["status"] for k in keys.values()} == {
            "under_test"
        }
        assert all(cv.latest_version(db, hyp.KIND, k) == 2 for k in keys.values())
        grown = {t for t, n in rows_of(db).items() if n != tables[t]}
    # nothing active changed: no assignment, no portfolio, no lifecycle or approval record, no PAPER or broker row, no formal trial
    assert grown == {
        "config_versions",
        "config_audit_events",
        "research_jobs",
        "research_evidence",
        "research_evidence_trades",
        "campaign_jobs",
    }
    return {"good": good, "bad": bad, "keys": keys, "state": state, "evidence": evidence,
            "counted": (after["n_sel"] - before["n_sel"], after["n_raw"] - before["n_raw"])}  # fmt: skip


def stops_before_paper(db: Any, actor: str, version: str) -> None:
    """5. and 6.: the formal chain knows neither the winner nor the loser of a campaign."""
    # BREAK: a campaign never makes a formal trial; ``qualification_passed`` needs a factory campaign with a recorded PASS
    assert lifecycle.lifecycle_state(version, db) == "registered"
    with pytest.raises(lifecycle.VersionLifecycleError) as refused:
        lifecycle.transition_version(
            db, version, "request_holdout", actor=actor, reason="synthetic"
        )
    assert refused.value.code == "not_allowed"
    # the production policy and the test-only seam refuse alike: the seam replaces a hold-out, never a qualification
    for policy in (promotion.production_policy(db), promotion.synthetic_test_policy(db)):
        for action in lifecycle.PROMOTION_ACTIONS:
            with pytest.raises(lifecycle.VersionLifecycleError) as refused:
                promotion.request_approval(
                    db, version, action, actor=actor, reason="synthetic", policy=policy
                )
            assert refused.value.code == "not_allowed"
    with pytest.raises(holdout.HoldoutError) as unqualified:
        holdout.guard(
            db,
            version,
            source=holdout.SyntheticHoldout(data=(1.0,)),
            environ={},
            allow_synthetic=True,
        )
    assert unqualified.value.code == "holdout_needs_qualified"
    # the one PAPER door open to it is open to every registered version, the loser too: the operator's own experiment on the EA, no qualification
    allowed = {
        a.action for a in lifecycle.actions(db, lifecycle.version_state(db, version)) if a.allowed
    }
    assert (
        allowed == {"start_experimental_paper", "disable", "archive"}
        and manager.ea_compatible(db, version)["compatible"] is True
    )
    # BREAK: there is no challenger. The replay that could be one is not released, and nothing calls ``enroll``
    with pytest.raises(cv.VersionError) as closed:
        exploratory_paper.enroll(
            db,
            actor,
            strategy_version=version,
            campaign=None,
            cost_model="c" * 64,
            symbol="XAUUSD",
            timeframe="H1",
            eligible=True,
        )
    assert closed.value.code == "not_released" and manager.paper_paths(db) == {}


# ------------------------------------------------------------------------------------------------ steps 5 to 7
def test_a_synthetic_winner_ends_as_a_record(client: TestClient, lab: dict[str, Any]) -> None:
    """The label the production worker gives these files: the whole chain runs, and nothing counts, teaches or promotes."""
    run = chain(client, lab, "synthetic")
    worker = load(
        ROOT / "deploy" / "research-worker" / "research_worker.py", "techi_research_worker_flow"
    )
    assert {worker.authorization_for(lab["store"].root, lab[s]) for s in ("dev", "rob")} == {
        "synthetic"
    }
    assert run["counted"] == (0, 0) and not any(e.learning_eligible for e in run["evidence"])
    good, bad, actor = run["good"], run["bad"], lab["actor"]
    with _ctx(client).database.session() as db:
        for name, to in (("goes on", "supported"), ("turns back", "rejected")):
            version = good if to == "supported" else bad
            ref = next(e.evidence_id for e in run["evidence"] if e.strategy_version == version)
            with pytest.raises(cv.VersionError, match="not learning-eligible"):
                status(db, actor, run["keys"][name], to, evidence_refs=[ref])
        assert (
            campaigns.history_block(db, "next", good) is None
        )  # a later generation is told nothing
        seen = manager.research_results(db, only=good)[good]
        assert (seen["stage"], seen["development"], seen["paper"]["exploratory_eligible"]) == (
            None,
            "no_evidence",
            False,
        )
        # the campaign's own page agrees; its verdict names the stages that passed, and is no permission
        shown = next(
            p for p in run["state"]["outcome"]["exploratory_paper"] if p["strategy_version"] == good
        )
        assert (shown["eligible"], shown["auto_enroll"], shown["reason"]) == (False, False, "passed on synthetic data: no evidence")
        assert campaigns.candidate_verdicts(
            db, run["state"]["outcome"]["evaluations"], run["state"]["outcome"]
        ) == {good: "robust_candidate"}
        for version in (good, bad):
            stops_before_paper(db, actor, version)


def test_what_the_chain_teaches_with_development_evidence(
    client: TestClient, lab: dict[str, Any]
) -> None:
    """The same synthetic bars under the label of development data, as the campaign tests use it, to reach the counting and the learning.
    BREAK: the importer takes the label from the bundle and does not compare it with the registered data set, whose source is "synthetic"."""
    run = chain(client, lab, "authorized_dev")
    good, bad, actor = run["good"], run["bad"], lab["actor"]
    assert {p["strategy_version"]: p["eligible"] for p in run["state"]["outcome"]["exploratory_paper"]} == {good: True, bad: False}  # fmt: skip
    # two first runs and one second period count for the selection; the three stress runs only as executions
    # BREAK: each idea allowed ONE counted trial, "goes on" used two: ``study.trial_budget`` is written down and never checked
    assert run["counted"] == (3, 6) and STUDY["trial_budget"] == 1
    first = {
        v: next(r for r in e["stages"]["development"]["runs"] if r["role"] == "gating")
        for v, e in run["state"]["outcome"]["evaluations"].items()
    }
    assert [first[v]["preregistered"][0]["result"] for v in (good, bad)] == [
        "pass",
        "fail",
    ]  # the prediction written in step 1 judged the run
    with _ctx(client).database.session() as db:
        # the loser gives a reason, a rejected idea and lessons for the next generation
        for name, to, version in (("goes on", "supported", good), ("turns back", "rejected", bad)):
            assert (
                status(
                    db, actor, run["keys"][name], to, evidence_refs=[first[version]["evidence"]]
                )["status"]
                == to
            )
        reasons = run["state"]["outcome"]["evaluations"][bad]["stages"]["development"]["reasons"]
        assert "base: G1 fail" in reasons and any(
            "preregistered summary.expectancy" in r for r in reasons
        )
        history = campaigns.history_block(db, "next", bad, diversity=True)
        assert history is not None and history["retrieval"]["versions"] == 2
        assert "negative_execution_adjusted_gross" in {x["kind"] for x in history["lessons"]}
        [tested] = history["tested_mechanisms"]
        again = candidates.mechanism_signature(rules("SF-FLOW-AGAIN", "sell"))
        assert (
            again["signature"] == tested["signature"]
            and again["variant_signature"] in tested["tested_variants"]
        )
        # BREAK: the history knows the repeated loser and refuses nothing yet (two losers and no winner of the mechanism are needed, and only
        # the AI generator asks); the list of ended families is written by hand, so it does not know it either
        assert candidates.diversity_problems(again, history) == []
        assert [f.key for f in knowledge.closed_for("XAUUSD", "M5", "scalping")] == [
            "closed-candle-scalping"
        ]
        assert knowledge.closed_for("XAUUSD", "H1", "intraday", again["tags"]) == []
        assert (
            hyp.create(db, actor, idea("turns back, once more"))["content"]["status"] == "proposed"
        )
        # the research page says how far it came, and that this is no qualification
        seen = manager.research_results(db, only=good)[good]
        assert (
            seen["stage"] == "exploratory_paper_eligible"
            and "never a formal qualification" in seen["qualification"]
        )
        assert manager.research_results(db, only=bad)[bad]["stage"] == "research_eligible"
        for version in (good, bad):
            stops_before_paper(db, actor, version)

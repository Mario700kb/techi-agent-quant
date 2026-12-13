"""Strategy Factory 2.1: the progressive screening job (``ScreenJob.fitness``) end to end in the sandbox code, the job
contract (absent = the 2.0 job, byte for byte) and the controller's configuration and job wiring.

SYNTHETIC data only (the seeded third-party bars of ``test_sf2_screening``); no network, no Docker, no paid call."""

from __future__ import annotations

from typing import Any

import pytest

from maq_api.evolution import controller
from maq_api.evolution import fitness as fit
from maq_api.research import jobs
from research_engine import edge, runner

from .test_sf2_screening import batch_bytes, dump, screen, screen_job, specs

FITNESS = {"engine": "techi-sf21-edge/1", "bank": 5, "min_trades": 1, "l2_seeds": 16, "l3_seeds": 32,
           "l3_threshold": -8.0, "quarter_min_trades": 1}  # fmt: skip


@pytest.fixture(scope="module")
def pair() -> tuple[dict[str, Any], dict[str, Any]]:
    batch = batch_bytes([dump(s) for s in specs()])
    plain = screen(screen_job(batch), batch)
    edged = screen(screen_job(batch, fitness=FITNESS), batch)
    return plain, edged


def test_without_fitness_the_job_and_result_are_the_sf20_ones(pair: Any) -> None:
    plain, _ = pair
    assert "fitness" not in plain and all("edge" not in r for r in plain["results"])
    job = jobs.parse_spec(screen_job(b"x"))
    assert "fitness" not in jobs.canonical(job)  # every existing job hash is unchanged


def test_with_fitness_the_engine_metrics_are_unchanged_and_an_edge_block_is_added(
    pair: Any,
) -> None:
    plain, edged = pair
    # v03.17.1 (F3) / v03.18.0 (F10): a fitness job adds ONLY the behavioural fingerprint and the marked-equity
    # drawdown diagnostic per scenario; every engine metric is equal
    added = ("fingerprint", "max_drawdown_marked")
    stripped = [{name: {k: v for k, v in sc.items() if k not in added} for name, sc in r["scenarios"].items()}
                for r in edged["results"]]  # fmt: skip
    assert [r["scenarios"] for r in plain["results"]] == stripped
    assert all("fingerprint" not in sc for r in plain["results"] for sc in r["scenarios"].values())
    assert all("fingerprint" in sc for r in edged["results"] for sc in r["scenarios"].values())
    tele = edged["fitness"]
    assert tele["engine"] == fit.EDGE_ENGINE
    assert tele["level1_only"] + tele["level2"] == len(edged["results"])
    for r in edged["results"]:
        block = r["edge"]
        assert block["format"] == edge.EDGE_FORMAT
        if block["level"] >= 2:
            assert set(block["scenarios"]) == {"base", "combined_stress"}
    # threshold -8: every level-2 candidate is confirmed at level 3 with the confirmation bank
    assert tele["level3"] == tele["level2"]
    assert tele["benchmark_simulations"] == tele["level2"] * 2 * (16 + 32)


def test_level_one_stops_candidates_below_the_trade_floor() -> None:
    batch = batch_bytes([dump(s) for s in specs()])
    out = screen(screen_job(batch, fitness={**FITNESS, "min_trades": 1000}), batch)
    assert all(
        r["edge"]["level"] == 1 and r["edge"]["status"] == "insufficient_trades"
        for r in out["results"]
    )
    assert out["fitness"]["benchmark_simulations"] == 0


def test_the_screen_result_is_deterministic(pair: Any) -> None:
    _, edged = pair
    batch = batch_bytes([dump(s) for s in specs()])
    again = screen(screen_job(batch, fitness=FITNESS), batch)
    strip = lambda d: {k: v for k, v in d.items() if k != "fitness"}  # noqa: E731 - wall-clock telemetry differs
    assert strip(again) == strip(edged)


def test_the_fitness_block_is_closed_and_bounded() -> None:
    for bad in ({**FITNESS, "engine": "other"}, {**FITNESS, "l2_seeds": 5000}, {**FITNESS, "extra": 1},
                {**FITNESS, "l3_threshold": 99.0}):  # fmt: skip
        with pytest.raises(jobs.JobError):
            jobs.parse_spec(screen_job(b"x", fitness=bad))


def test_the_engine_identity_includes_the_edge_module() -> None:
    assert "edge.py" in runner.ENGINE_FILES


# ---------------------------------------------------------------------------- controller configuration and wiring
def _generation(**evolution: Any) -> dict[str, Any]:
    return {"research_mode": "local", "templates": ["t" * 64], "evolution": evolution}


def test_the_fitness_setting_is_optional_and_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    import maq_api.evolution as package

    monkeypatch.setattr(package, "LOCAL_EVOLUTION_RELEASED", True)
    legacy = controller.validate_config(_generation())
    assert (
        legacy is not None and "fitness" not in legacy
    )  # absent = /1, the 2.0 config byte for byte
    assert controller.validate_config(_generation(fitness=fit.FITNESS_FORMAT)) == legacy
    v2 = controller.validate_config(_generation(fitness=fit.FITNESS_FORMAT_V2))
    assert v2 is not None and v2["fitness"] == fit.FITNESS_FORMAT_V2
    with pytest.raises(controller.EvolutionRefused):
        controller.validate_config(_generation(fitness="techi-sf2-fitness/9"))


def test_a_v2_campaign_screens_with_its_frozen_seed_bank_and_a_v1_campaign_does_not() -> None:
    v1 = {"config": {"min_trades": 40}}
    assert controller._screen_fitness(v1) == {}
    evo = {"config": {"min_trades": 40, "fitness": fit.FITNESS_FORMAT_V2},
           "edge": {"bank": 123, **controller.EDGE_SETTINGS}}  # fmt: skip
    block = controller._screen_fitness(evo)["fitness"]
    job = jobs.parse_spec(screen_job(b"x", fitness=block))
    assert isinstance(job, jobs.ScreenJob) and job.fitness is not None and job.fitness.bank == 123
    assert (
        controller._keys(evo) == fit.OBJECTIVE_KEYS_V2
        and controller._keys(v1) == fit.OBJECTIVE_KEYS
    )


def test_the_v2_selection_rule_adds_a_positive_confirmation_edge() -> None:
    ok = {
        "status": "ok",
        "scenarios": {"combined_stress": {"net": 10.0, "expectancy_r": 0.1, "trades": 50}},
    }
    assert controller.selection_passes(ok, 31) is True
    rule = controller.SELECTION_RULE_V2
    assert controller.selection_passes({**ok, "edge": {"worst_edge_z": 0.4}}, 31, rule=rule) is True
    assert (
        controller.selection_passes({**ok, "edge": {"worst_edge_z": -0.1}}, 31, rule=rule) is False
    )
    assert (
        controller.selection_passes(ok, 31, rule=rule) is False
    )  # no confirmation evidence = not selected
    assert "techi-sf2-selection-rule/2" in rule and controller.SELECTION_RULE.startswith(
        "techi-sf2-selection-rule/1"
    )

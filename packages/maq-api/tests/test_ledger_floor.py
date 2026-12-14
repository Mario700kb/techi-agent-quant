"""MCI: the trial-ledger floor survives a recovery from an older database (fail closed, never a reduced burden)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from maq_api.research import ledger_floor, trial_ledger

ROOT = Path(__file__).resolve().parents[3]


def test_the_floor_is_the_last_reviewed_production_snapshot() -> None:
    lines = (ROOT / "docs/evidence/ledger/LEDGER_SNAPSHOTS.jsonl").read_text().splitlines()
    last = json.loads(lines[-1])
    f = ledger_floor.FLOOR
    assert (f["n_sel"], f["n_raw"], f["n_conf"]) == (last["n_sel"], last["n_raw"], last["n_conf"]) == (4649, 5463, 0)
    assert all(last["components"][k] == v for k, v in f["components"].items())
    assert f["components"]["factor_looks"] == 72  # the FS-1 trials


def test_a_restored_older_ledger_refuses_the_binding_n(monkeypatch: pytest.MonkeyPatch) -> None:
    ledger_floor.use_test_floor(None)  # the real production floor
    older = {"status": "complete", "n_sel": 4577, "n_raw": 5391,
             "components": {"factor_looks": 0, "factor_executions": 0, "evolution_screened_hypotheses": 4374,
                            "research_trials": 401, "factory_runs": 270}}  # fmt: skip
    with pytest.raises(trial_ledger.IncompleteAccounting) as refused:
        trial_ledger.binding_n_sel(older)
    assert any("factor_looks 0 < floor 72" in r for r in refused.value.reasons)
    current = {**older, "n_sel": 4649, "n_raw": 5463,
               "components": {**older["components"], "factor_looks": 72, "factor_executions": 72}}
    assert trial_ledger.binding_n_sel(current) == 4649
    grown = {**current, "n_sel": 4700, "n_raw": 5600}
    assert ledger_floor.regressions(grown) == []
    assert ledger_floor.regressions(current, n_conf=-1)


def test_a_snapshot_needs_a_complete_unregressed_ledger() -> None:
    ledger_floor.use_test_floor(None)
    current = {"status": "complete", "format": "techi-trial-accounting/3", "n_sel": 4650, "n_raw": 5470,
               "components": {"factor_looks": 72, "factor_executions": 72, "evolution_screened_hypotheses": 4374,
                              "research_trials": 402, "factory_runs": 270}}  # fmt: skip
    snap = ledger_floor.snapshot(current, n_conf=0, release="x", at="2026-12-14")
    assert snap["n_sel"] == 4650 and snap["components"]["factor_looks"] == 72
    with pytest.raises(ValueError):
        ledger_floor.snapshot({**current, "status": "incomplete"}, n_conf=0, release="x", at="y")
    with pytest.raises(ValueError):
        ledger_floor.snapshot({**current, "n_sel": 10}, n_conf=0, release="x", at="y")

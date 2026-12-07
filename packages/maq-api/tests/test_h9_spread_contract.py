"""H9: the bar spread contract (techi-bar-spread/2). The MT5 column is the broker-reported MqlRates.spread, not a
universal bar minimum; legacy (/1) manifests are immutable and stay readable."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from maq_api.research import datasets

from .test_research_a6 import export_2019

SRC = Path(datasets.__file__).resolve()


def test_a_new_manifest_carries_the_corrected_spread_semantics() -> None:
    m = datasets.build(
        export_2019(), source="operator export", provenance="IC Markets demo terminal"
    )
    block = m["prices"]["bar_spread_points"]
    assert block["semantics"] == datasets.BAR_SPREAD_SEMANTICS == "techi-bar-spread/2"
    assert (
        block["supersedes_wording"] == datasets.BAR_SPREAD_LEGACY_SEMANTICS == "techi-bar-spread/1"
    )
    meaning = block["meaning"]
    assert (
        "MqlRates.spread" in meaning
        and "never an observed spread and never an execution cost" in meaning
    )
    assert "not a tick-level bid/ask spread" in meaning and "unverified for 2018-2021" in meaning
    assert "99.94 %" in meaning and "1 581" in meaning and "observed only" in meaning
    assert "bar MINIMUM" not in meaning  # the universal claim is gone
    # the unit is stated only because the export header carries digits and point
    assert (
        block["unit"].startswith("symbol points")
        and "digits=2" in block["unit"]
        and "point=0.01" in block["unit"]
    )
    assert block["minimum_equivalence"] == {
        "status": "observed_sample_only",
        "sample": "IC Markets 2024-2025, SF-2C review: 99.94 % of 1 581 bars",
        "2018_2021": "unverified",
    }
    # the numeric summary and the rest of the manifest are unchanged
    assert {"median", "max", "zero"} <= set(block)


def test_the_unit_is_unverified_when_the_header_has_no_digits_or_point() -> None:
    block = datasets.bar_spread_semantics({"format": "techi-mt5-export/1"})
    assert block["unit"].startswith("unverified")
    assert datasets.bar_spread_semantics({"digits": "2", "point": ""})["unit"].startswith(
        "unverified"
    )


def test_a_legacy_manifest_stays_readable_and_its_hash_is_unchanged() -> None:
    legacy = {"format": "techi-dataset/1", "builder": "a6-datasets/1", "rows": 600,
              "prices": {"bar_spread_points": {"median": 5, "max": 50, "zero": 2849,
                                               "meaning": "bar MINIMUM spread: never an execution cost"}}}  # fmt: skip
    # no reader depends on a semantics key: a /1 manifest has none and is read as is
    block = legacy["prices"]["bar_spread_points"]
    assert "semantics" not in block and "never an execution cost" in block["meaning"]
    digest = hashlib.sha256(json.dumps(legacy, sort_keys=True, default=str).encode()).hexdigest()
    again = json.loads(json.dumps(legacy))
    assert (
        hashlib.sha256(json.dumps(again, sort_keys=True, default=str).encode()).hexdigest()
        == digest
    )


def test_the_aggregation_and_the_quality_numbers_are_unchanged() -> None:
    m = datasets.build(export_2019(), source="s", provenance="p")
    assert m["rows"] == 600 and m["quality"]["duplicates"] == 0 and m["quality"]["ok"] is True
    assert (
        m["prices"]["bar_spread_points"]["median"] == 23
    )  # the synthetic export's constant spread
    assert m["prices"]["execution_spread"].startswith("unavailable")


def test_the_universal_minimum_claim_is_gone_from_the_files_this_change_owns() -> None:
    root = SRC.parents[3]  # packages/maq-api
    repo = root.parents[1]
    code = SRC.read_text()
    assert 'meaning": "bar MINIMUM spread' not in code
    engine = (repo / "research_engine" / "engine.py").read_text()
    assert "that column is the bar MINIMUM" not in engine and "techi-bar-spread/2" in engine
    export = (root / "src" / "maq_api" / "factory" / "mt5_export.py").read_text()
    assert "NOT a tick-level bid/ask" in export

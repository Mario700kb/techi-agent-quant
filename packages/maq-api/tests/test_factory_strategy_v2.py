"""B3: the techi-strategy/2 grammar, techi-strategy/1 backward compatibility and the frozen B3 wave-1 files.

Synthetic and file-only: no market data, no database, no registry write, no backtest.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from maq_api.factory import registry
from maq_api.factory.spec import FORMAT, FORMAT_V2, StrategySpec, load
from maq_api.services import research_experiments as rx
from maq_api.services import research_hypotheses as rh

ROOT = Path(__file__).resolve().parents[3]
B3 = ROOT / "docs" / "phase-3" / "b3"
INDEX = json.loads((B3 / "B3_WAVE1_INDEX.json").read_text(encoding="utf-8"))

# Version ids computed with the techi-strategy/1-only spec.py BEFORE the techi-strategy/2 extension
# (2026-12-03). They must never change: an optional field added later is excluded from the canonical JSON.
V1_BASELINE = {
    "config/strategies/SF-XAU-H1-MOM-001.v0.4.yaml": "4416e15f0c7db6db04d104a5e2b89d13535372d2be7ef9f9dec3ea2d89bc4812",
    "config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml": "5340e645e332c8667ae9cfd4f80c00a7bc9cff702e0607435c09c80708223e70",
    "config/strategies/SF-XAU-M5-MOM-001.v0.1.yaml": "f12d8a5074c9431263c138813bb478741dc3930ed2fa3713046afefc5197e33e",
    "config/strategies/SF-XAU-M5-MOM-001.v0.2.yaml": "ac32c7299ce004337311a13d5c6f3f8a889b77efacf6a79339de046fca077853",
    "config/strategies/SF-XAU-M5-MOM-001.v0.3.1.yaml": "8a083990295cad3528e71744ec15e4048df11207fba9a9fc8a30be1ad964236a",
    "config/strategies/SF-XAU-M5-MOM-001.v0.3.yaml": "d1e9e84f349105d975f4ea3673a1a46ab2dd008f8ed0445f91f4d5c7bdfd5217",
    # H7 (2026-12-07): the M5 scalping research template (v0.3.1 with a 6-bar time limit)
    "config/strategies/SF-XAU-M5-MOM-001.v0.5.yaml": "d000408ce4ac194f3c7c0a7714949da1490fe3b2bf81f00939eec4a99962b30c",
    # H7 (2026-12-07): the H1 swing research template (v0.4 with a 48-bar time limit)
    "config/strategies/SF-XAU-H1-MOM-001.v0.5.yaml": "638d3b80bb19d129a12216a1ca6ca0530cdd153c29c3fee21126c26990af07a8",
}  # fmt: skip
VECTORS = "tests/fixtures/ea_protocol_vectors.json"
VECTOR_SPEC_ID = "5340e645e332c8667ae9cfd4f80c00a7bc9cff702e0607435c09c80708223e70"
V2_INDICATOR_FIELDS = ("subtrahend", "clock", "at", "timeframe")
V2_EXIT_FIELDS = (
    "stop_level",
    "take_profit_r",
    "at_time",
    "min_stop_distance",
    "max_stop_distance",
)


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _vector_specs() -> list[tuple[str, dict[str, Any]]]:
    found: list[tuple[str, dict[str, Any]]] = []

    def walk(obj: Any, path: str) -> None:
        if isinstance(obj, dict):
            if obj.get("format") == FORMAT and "indicators" in obj:
                found.append((path, obj))
            for k, v in obj.items():
                walk(v, f"{path}/{k}")
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                walk(v, f"{path}/{i}")

    walk(json.loads((ROOT / VECTORS).read_text(encoding="utf-8")), "")
    return found


def _template() -> dict[str, Any]:
    return _yaml(ROOT / "config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml")


def _h3() -> dict[str, Any]:
    return _yaml(B3 / "strategies" / "SF-XAU-B3-H3-SPB.v0.1.yaml")


# ============================================================================ techi-strategy/1 compatibility
class TestV1Compatibility:
    @pytest.mark.parametrize("rel", sorted(V1_BASELINE))
    def test_every_bundled_v1_spec_keeps_its_version_id(self, rel: str) -> None:
        spec = load(_yaml(ROOT / rel))
        assert spec.format == FORMAT
        assert spec.version_id() == V1_BASELINE[rel]
        assert spec.v2_features() == []
        assert spec.requires_session_clock() is False

    def test_the_baseline_covers_every_bundled_file(self) -> None:
        bundled = {f"config/strategies/{p.name}" for p in registry.bundled_files(ROOT / "config")}
        assert bundled == set(V1_BASELINE), "a new bundled spec needs its pinned id here"

    def test_every_protocol_vector_spec_keeps_its_version_id(self) -> None:
        specs = _vector_specs()
        assert len(specs) == 5
        for _path, data in specs:
            assert load(data).version_id() == VECTOR_SPEC_ID

    @pytest.mark.parametrize("rel", sorted(V1_BASELINE))
    def test_no_v2_key_reaches_the_canonical_json(self, rel: str) -> None:
        canonical = json.loads(load(_yaml(ROOT / rel)).canonical())
        for indicator in canonical["indicators"].values():
            assert not set(indicator) & set(V2_INDICATOR_FIELDS)
        assert not set(canonical["exits"]) & set(V2_EXIT_FIELDS)
        assert all("once_per" not in e for e in canonical["entries"])
        assert "time_window" not in canonical.get("filters", {})

    @pytest.mark.parametrize("rel", sorted(V1_BASELINE))
    def test_every_dump_omits_absent_v2_fields(self, rel: str) -> None:
        # parity checks and stored copies compare WHOLE dumps (not only exclude_none ones)
        spec = load(_yaml(ROOT / rel))
        for dump in (
            spec.model_dump(),
            spec.model_dump(mode="json"),
            json.loads(spec.model_dump_json()),
        ):
            for indicator in dump["indicators"].values():
                assert not set(indicator) & set(V2_INDICATOR_FIELDS)
            assert not set(dump["exits"]) & set(V2_EXIT_FIELDS)
            assert all("once_per" not in e for e in dump["entries"])
            assert dump["filters"] is None or "time_window" not in dump["filters"]
        for indicator in spec.indicators.values():
            assert not set(indicator.model_dump(mode="json")) & set(V2_INDICATOR_FIELDS)

    def test_v2_fields_still_serialize_when_used(self) -> None:
        dump = load(_h3()).model_dump(mode="json")
        assert dump["indicators"]["depth_long"]["subtrahend"] == "pl"
        assert dump["indicators"]["atr_h1"]["timeframe"] == "H1"
        assert dump["exits"]["stop_level"] == {"buy": "pl", "sell": "ph"}
        assert dump["entries"][0]["once_per"] == "pl"
        assert len(dump["filters"]["time_window"]) == 2
        assert load(dump).version_id() == load(_h3()).version_id()  # a dump reloads to the same id

    def test_the_same_content_as_v2_is_valid_but_another_version(self) -> None:
        data = _template()
        v2 = load({**data, "format": FORMAT_V2})
        assert v2.v2_features() == []
        assert v2.version_id() != load(data).version_id()  # the format is part of the identity

    @pytest.mark.parametrize(
        "mutate",
        [
            lambda d: d["indicators"].update(
                {"dd": {"kind": "diff", "period": 1, "source": "close", "subtrahend": "ema20"}}
            ),
            lambda d: d["indicators"]["atr14"].update({"timeframe": "H1"}),
            lambda d: d["indicators"].update(
                {
                    "so": {
                        "kind": "session_open",
                        "period": 1,
                        "source": "open",
                        "clock": "london",
                        "at": "08:00",
                    }
                }
            ),
            lambda d: d["indicators"].update(
                {"pl": {"kind": "lowest_since_highest", "period": 24}}
            ),
            lambda d: d["exits"].update({"take_profit_r": 2.0, "take_profit_atr": None}),
            lambda d: d["exits"].update({"at_time": {"clock": "new_york", "time": "15:55"}}),
            lambda d: d["exits"].update({"min_stop_distance": 3.0}),
            lambda d: d["exits"].update({"max_stop_distance": {"factor": 3.0, "of": "atr14"}}),
            lambda d: d["exits"].update({"stop_level": {"buy": "ll10", "sell": "hh10"}}),
            lambda d: d["filters"].update(
                {"time_window": [{"clock": "utc", "start": "08:00", "end": "09:00"}]}
            ),
        ],
    )
    def test_a_v1_document_refuses_every_v2_element(self, mutate: Any) -> None:
        data = _template()
        mutate(data)
        with pytest.raises(ValidationError, match="techi-strategy/1 does not allow"):
            load(data)

    def test_a_v1_document_refuses_once_per(self) -> None:
        data = _template()
        data["indicators"]["pl"] = {"kind": "lowest_since_highest", "period": 24}
        data["entries"][0]["once_per"] = "pl"
        with pytest.raises(ValidationError, match="techi-strategy/1 does not allow"):
            load(data)

    def test_unknown_fields_stay_refused(self) -> None:
        for where in ("top", "indicator", "exits", "entry"):
            data = _template()
            target = {"top": data, "indicator": data["indicators"]["atr14"], "exits": data["exits"],
                      "entry": data["entries"][0]}[where]  # fmt: skip
            target["surprise"] = 1
            with pytest.raises(ValidationError):
                load(data)


# ============================================================================ techi-strategy/2 grammar
def _expect_refusal(data: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        load(data)


class TestV2Grammar:
    def test_the_h3_file_is_valid(self) -> None:
        spec = load(_h3())
        assert spec.format == FORMAT_V2
        assert spec.requires_session_clock()

    def test_diff_needs_its_subtrahend_and_period_one(self) -> None:
        data = _h3()
        del data["indicators"]["depth_long"]["subtrahend"]
        _expect_refusal(data, "subtrahend is required by diff")
        data = _h3()
        data["indicators"]["depth_long"]["period"] = 2
        _expect_refusal(data, "period is unused and must be 1")
        data = _h3()
        data["indicators"]["hh24"]["subtrahend"] = "pl"
        _expect_refusal(data, "allowed only there")
        data = _h3()
        data["indicators"]["depth_long"]["subtrahend"] = "nope"
        _expect_refusal(data, "unknown subtrahend")
        data = _h3()
        data["indicators"]["depth_long"]["subtrahend"] = "depth_long"
        _expect_refusal(data, "reads itself")

    def test_diff_cycles_are_refused(self) -> None:
        data = _h3()
        data["indicators"]["a1"] = {
            "kind": "diff",
            "period": 1,
            "source": "close",
            "subtrahend": "a2",
        }
        data["indicators"]["a2"] = {
            "kind": "diff",
            "period": 1,
            "source": "a1",
            "subtrahend": "open",
        }
        _expect_refusal(data, "cycle")

    def test_session_open_shape(self) -> None:
        base = _yaml(B3 / "strategies" / "SF-XAU-B3-H1-TSM.v0.1.yaml")
        data = copy.deepcopy(base)
        del data["indicators"]["anchor"]["clock"]
        _expect_refusal(data, "clock and at are required by session_open")
        data = copy.deepcopy(base)
        data["indicators"]["anchor"]["at"] = "8:00"
        _expect_refusal(data, "at")
        data = copy.deepcopy(base)
        data["indicators"]["anchor"]["at"] = "24:00"
        _expect_refusal(data, "at")
        data = copy.deepcopy(base)
        data["indicators"]["anchor"]["clock"] = "tokyo"
        _expect_refusal(data, "clock")
        data = copy.deepcopy(base)
        data["indicators"]["anchor"]["source"] = "rl"
        _expect_refusal(data, "session_open reads a price field")
        data = copy.deepcopy(base)
        data["indicators"]["atr_h1"]["clock"] = "london"
        _expect_refusal(data, "allowed only there")

    def test_higher_timeframe_rules(self) -> None:
        data = _h3()
        data["indicators"]["pl"]["timeframe"] = "H1"
        _expect_refusal(data, "higher timeframe is allowed for")
        data = _h3()
        data["timeframe"] = "H1"
        _expect_refusal(data, "must be higher than the decision timeframe")
        data = _h3()
        data["indicators"]["x"] = {"kind": "sma", "period": 3, "source": "atr_h1"}
        _expect_refusal(data, "only a diff may read the higher-timeframe indicator")
        data = _h3()
        data["indicators"]["x"] = {
            "kind": "sma",
            "period": 3,
            "source": "atr_m5",
            "timeframe": "H1",
        }
        _expect_refusal(data, "reads a price field of that timeframe")
        data = _h3()  # M15 decision bars with an M15 'higher' timeframe: refused
        data["timeframe"] = "M15"
        data["indicators"]["atr_h1"]["timeframe"] = "M15"
        _expect_refusal(data, "must be higher")

    def test_exit_rules(self) -> None:
        data = _h3()
        data["exits"]["take_profit_atr"] = 2.0
        _expect_refusal(data, "take_profit_atr or take_profit_r, not both")
        data = _h3()
        for key in ("take_profit_r", "max_bars", "at_time"):
            del data["exits"][key]
        _expect_refusal(data, "need a target, max_bars or at_time")
        data = _h3()
        data["exits"]["stop_level"] = {"buy": "pl"}
        _expect_refusal(data, "no level for the sell entry")
        data = _h3()
        data["exits"]["stop_level"]["sell"] = "nope"
        _expect_refusal(data, "unknown references")
        data = _h3()
        data["exits"]["max_stop_distance"] = {"factor": -1.0, "of": "atr_h1"}
        _expect_refusal(data, "factor > 0")
        data = _h3()
        data["exits"]["min_stop_distance"] = 0
        _expect_refusal(data, "min_stop_distance")
        data = _h3()
        data["exits"]["at_time"] = {"clock": "new_york", "time": "16:55", "extra": 1}
        _expect_refusal(data, "extra")
        data = _h3()
        data["exits"]["trailing"] = "atr"
        _expect_refusal(data, "trailing")

    def test_once_per_names_a_since_extreme_indicator(self) -> None:
        data = _h3()
        data["entries"][0]["once_per"] = "hh24"
        _expect_refusal(data, "once_per must name")

    def test_time_window_rules(self) -> None:
        data = _h3()
        data["filters"]["time_window"] = [{"clock": "utc", "start": "22:00", "end": "02:00"}]
        _expect_refusal(data, "start < end")
        data = _h3()
        data["filters"]["time_window"] = []
        _expect_refusal(data, "time_window")
        data = _h3()
        data["filters"]["time_window"][0]["days"] = "mon"
        _expect_refusal(data, "days")

    def test_v2_features_and_session_clock_flags(self) -> None:
        spec = load(_h3())
        features = spec.v2_features()
        assert "exits.stop_level" in features and "entries.buy.once_per" in features
        assert "indicators.pl: kind lowest_since_highest" in features
        clockless = _h3()
        del clockless["filters"]["time_window"]
        del clockless["exits"]["at_time"]
        assert load(clockless).requires_session_clock() is False  # HTF + diff need no clock


# ============================================================================ the frozen B3 wave-1 files
class TestB3WaveOne:
    def test_the_index_pins_every_version(self) -> None:
        rows = INDEX["strategies"]
        assert len(rows) == 6
        for row in rows:
            spec = load(_yaml(ROOT / row["file"]))
            assert spec.version_id() == row["version_id"], row["file"]
            assert (spec.strategy_id, spec.version, spec.format) == (
                row["strategy_id"],
                row["version"],
                row["format"],
            )
            assert spec.requires_session_clock() is row["requires_session_clock"]
            assert spec.v2_features() == row["v2_features"]
            assert spec.status == "RESEARCH" and spec.blockers() == []
            assert spec.optimisation == "none" and spec.exits.trailing == "none"

    def test_files_are_not_bundled_for_registration(self) -> None:
        bundled = {p.name for p in registry.bundled_files(ROOT / "config")}
        assert not any(row["file"].split("/")[-1] in bundled for row in INDEX["strategies"])

    def test_h5_is_techi_strategy_1(self) -> None:
        for row in INDEX["strategies"]:
            if row["hypothesis"] == "B3-H5":
                spec = load(_yaml(ROOT / row["file"]))
                assert spec.format == FORMAT and spec.v2_features() == []
                assert spec.timeframe == "M15"
                assert spec.requires_session_clock() is False

    def test_h1_and_h3_are_techi_strategy_2(self) -> None:
        for row in INDEX["strategies"]:
            if row["hypothesis"] in ("B3-H1", "B3-H3"):
                assert load(_yaml(ROOT / row["file"])).format == FORMAT_V2

    @pytest.mark.parametrize("hyp", ["B3-H5", "B3-H1", "B3-H3"])
    def test_the_variant_differs_only_in_the_pre_declared_value(self, hyp: str) -> None:
        primary, variant = (r for r in INDEX["strategies"] if r["hypothesis"] == hyp)
        assert (primary["role"], variant["role"]) == ("primary", "variant")
        assert (primary["trial_kind"], variant["trial_kind"]) == (
            "independent_hypothesis",
            "variant",
        )
        (name,) = primary["parameter"]
        a, b = (json.loads(load(_yaml(ROOT / r["file"])).canonical()) for r in (primary, variant))
        for doc in (a, b):
            doc.pop("description")
            doc.pop("strategy_id")
        old, new = primary["parameter"][name], variant["parameter"][name]
        assert old != new
        text_a = json.dumps(a, sort_keys=True)
        # every occurrence of the primary value (with its sign) becomes the variant value; nothing else
        swapped = text_a.replace(f'"factor": {old}', f'"factor": {new}').replace(
            f'"factor": {-old}', f'"factor": {-new}'
        )
        assert swapped != text_a
        assert swapped == json.dumps(b, sort_keys=True)

    def test_research_risk_assumptions(self) -> None:
        for row in INDEX["strategies"]:
            spec = load(_yaml(ROOT / row["file"]))
            risk = spec.risk
            assert (risk.risk_per_trade, risk.max_positions, risk.max_daily_loss) == (
                0.0025,
                1,
                0.01,
            )
            assert spec.engine == "gold_bot"
            assert "research-only, unqualified" in spec.description
            assert "Lineage:" in spec.description and "Prior-evidence exposure:" in spec.description

    def test_stop_floor_is_three_usd_in_every_version(self) -> None:
        for row in INDEX["strategies"]:
            spec = load(_yaml(ROOT / row["file"]))
            ex = spec.exits
            if ex.stop_level is not None:  # H3: a structural stop with an explicit floor and cap
                assert ex.min_stop_distance == 3.0
                assert ex.max_stop_distance is not None and ex.max_stop_distance.factor == 3.0
                continue
            # H5 / H1: ATR stops; the floor is the entry condition atr >= 3.0 / stop_loss_atr
            for entry in spec.entries:
                floors = [c for c in entry.all if c.left == ex.atr and c.op == "ge"]
                assert len(floors) == 1
                assert isinstance(floors[0].right, float)
                assert floors[0].right * ex.stop_loss_atr == pytest.approx(3.0)

    def test_lineage_and_exposure_in_descriptions(self) -> None:
        texts = {
            r["hypothesis"]: load(_yaml(ROOT / r["file"])).description for r in INDEX["strategies"]
        }
        assert "TX-XAU-M1-S03-BRK" in texts["B3-H5"] and "no C-span" in texts["B3-H5"]
        assert "none (a new family" in texts["B3-H1"] and "xauusd-factory-oos" in texts["B3-H1"]
        assert "TX-XAU-M1-S02-TPB" in texts["B3-H3"] and "xauusd-factory-oos" in texts["B3-H3"]


class _NoEvidence:
    """The registries look evidence up; a proposal has none."""

    def scalars(self, _stmt: Any) -> list[Any]:
        return []


class TestProposedManifests:
    @pytest.mark.parametrize("hyp", ["B3-H5", "B3-H1", "B3-H3"])
    def test_hypotheses_pass_the_registry_validator(self, hyp: str) -> None:
        body = json.loads((ROOT / INDEX["hypotheses"][hyp]).read_text(encoding="utf-8"))
        assert rh._validate(body, _NoEvidence()) == body  # type: ignore[arg-type]
        assert body["status"] == "proposed" and body["evidence_refs"] == []
        ids = sorted(r["version_id"] for r in INDEX["strategies"] if r["hypothesis"] == hyp)
        assert body["applies_to"] == ids
        assert body["prediction"] == {"metric": "r.mean", "direction": "at_least", "size": 0.1}
        assert body["source"] == ("mt5_research" if hyp == "B3-H3" else "external_research")

    def test_experiments_pass_the_registry_validator(self) -> None:
        seen: dict[str, list[str]] = {}
        for key, meta in INDEX["experiments"].items():
            body = json.loads((ROOT / meta["file"]).read_text(encoding="utf-8"))
            assert rx._validate(body, _NoEvidence()) == body  # type: ignore[arg-type]
            assert (body["purpose"], body["profile"], body["trials"]) == (
                "development",
                "RESEARCH",
                [],
            )
            assert "PROPOSED, not registered, not executed" in body["note"]
            seen[key] = body["selection_informed_by"]
            for row in INDEX["strategies"]:
                if row["hypothesis"] in meta["hypotheses"]:
                    assert row["version_id"] in body["note"]
        assert seen["wave1a"] == ["xauusd-factory-is"]  # H5: no C-span exposure
        assert seen["wave1b"] == ["xauusd-factory-is", "xauusd-factory-oos"]  # H1, H3: C-informed

    def test_no_validation_purpose_and_no_holdout(self) -> None:
        text = (B3 / "B3_WAVE1_INDEX.json").read_text(encoding="utf-8")
        for meta in INDEX["experiments"].values():
            body = json.loads((ROOT / meta["file"]).read_text(encoding="utf-8"))
            assert body["purpose"] != "validation"
            assert "xauusd-holdout" not in body["selection_informed_by"]
        assert '"never": "xauusd-holdout (H)"' in text

    def test_strategy_spec_model_is_the_loader(self) -> None:
        assert load is not None and StrategySpec.model_fields["format"].default == FORMAT

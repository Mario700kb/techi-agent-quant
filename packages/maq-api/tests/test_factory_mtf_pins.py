"""SF-MTF v03.4.7 pins: what the multi-timeframe work must NOT change (SYNTHETIC data only).

Every value below was computed at ``techi/sf2c`` 23d485c, BEFORE the multi-timeframe generator, backtest
and research changes, and is pinned so that a later change of the M5 path fails here:

* the generator contracts ``techi-generator/2`` (``SYSTEM``) and ``techi-generator/3`` (``SYSTEM_MARKET``),
  the answer schema and its provider form; ``SYSTEM_MARKET``'s sha is the one of campaign-2's
  pre-flight (``3a8c51dc...503e``) and ``SYSTEM``'s the one of campaign-1 (``e00a6ad3...``);
* the user prompt that ``build_prompt`` assembles for a given research context (v2/v3 layout);
* an M5 backtest trial on a synthetic export: the whole trial JSON and its run digests.
"""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace
from typing import Any

import pytest

from maq_api.factory import campaign as campaigns
from maq_api.factory import generator, research

from .test_factory_evidence import export_bytes

SYSTEM_SHA = "e00a6ad3b06ebadf7e797a1482c54c9ac238fb8df11fdc0001ef02989e6303c3"
SYSTEM_MARKET_SHA = "3a8c51dcde76cbabd0ceac08058363001a56d09a33790dc4b8c8edc09c86503e"
SCHEMA_SHA = "3f07344ad768bc9d6165f345a19469d00da7bc63ac735c8f5196541f8e37b544"
PROVIDER_SCHEMA_SHA = "ceb0e3af510f3ee37902f2aa7683be0629cc0c75fd19f149d4aeae3cdb835b3a"
LEGACY_PROMPT_SHA = "1fbb351cc8b884e3e87d7a87310ae349c18ce5d64d12da5f0b8b0f7bd79f46a2"
M5_TRIAL_SHA = "c7e816f0aa93c424ff20a90d18d55b258de2fbdde87aa4e0eca36aa703ea190c"
M5_RUN_DIGESTS_SHA = "d9020bca71360a39a51b47e40c18ff6a4f0a41f32be01aa1a8c8c9a93dccf6c6"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_the_v2_and_v3_generator_contracts_are_byte_identical() -> None:
    assert _sha(generator.SYSTEM) == SYSTEM_SHA
    assert _sha(generator.SYSTEM_MARKET) == SYSTEM_MARKET_SHA
    assert generator.schema_sha256() == SCHEMA_SHA
    assert _sha(json.dumps(generator.provider_schema(), sort_keys=True)) == PROVIDER_SCHEMA_SHA
    assert generator.GENERATOR_VERSION == "techi-generator/2"
    assert generator.GENERATOR_VERSION_MARKET == "techi-generator/3"
    assert generator.LEGACY_GENERATOR_VERSION == "techi-generator/1"


def _legacy_campaign(snapshot: bool) -> Any:
    pre: dict[str, Any] = {
        "parity_indicators": campaigns.PARITY_INDICATORS,
        "exit_bounds": campaigns.ExitBounds().model_dump(mode="json"),
        "budget": campaigns.Budget().model_dump(mode="json"),
    }
    if snapshot:
        pre["research_snapshot"] = {"sha256": "0" * 64}
    return SimpleNamespace(preregistration=pre, id=1, name="camp")


@pytest.mark.parametrize(
    ("snapshot", "version", "system_sha", "prompt_sha"),
    [
        (False, "techi-generator/2", SYSTEM_SHA, LEGACY_PROMPT_SHA),
        (True, "techi-generator/3", SYSTEM_MARKET_SHA, LEGACY_PROMPT_SHA),
    ],
)
def test_the_legacy_prompt_layout_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, snapshot: bool, version: str, system_sha: str, prompt_sha: str
) -> None:
    context = {"format": "techi-generation-context/2", "items": {"ds:x": 1.5}}
    monkeypatch.setattr(research, "build", lambda _s, _c: {"context": context, "refs": ["ds:x"]})
    monkeypatch.setattr(generator, "candidates_this_call", lambda _s, _c: 8)
    camp = _legacy_campaign(snapshot)
    prompt, ctx, refs = generator.build_prompt(None, camp)  # type: ignore[arg-type]
    assert ctx == context and refs == ["ds:x"]
    assert generator.generator_version(camp) == version  # type: ignore[arg-type]
    assert _sha(generator.system_prompt(camp)) == system_sha  # type: ignore[arg-type]
    assert _sha(prompt) == prompt_sha


def test_an_m5_backtest_trial_and_its_run_digests_are_unchanged() -> None:
    # the backtest engine is not shipped in the api image (release line): pinned where it exists
    pytest.importorskip("maq_api.factory.backtest")
    from .test_factory_backtest import _trial

    t = _trial(export_bytes(n=2500)[0])
    assert campaigns.canonical_sha([r["digest"] for r in t["runs"]]) == M5_RUN_DIGESTS_SHA
    assert campaigns.canonical_sha(t) == M5_TRIAL_SHA

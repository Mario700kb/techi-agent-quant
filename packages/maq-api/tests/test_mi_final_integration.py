"""Market Intelligence final integration: the immutable feature file travels registry -> campaign configuration ->
worker staging -> launcher -> sandbox runner -> feature engine -> strategy evaluation -> sealed result. Synthetic
fixtures only (no market data, no network, no AI)."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.factory import candidates as cands
from maq_api.factory.spec import load
from maq_api.features import featurefile, multiseries, registry
from maq_api.research import jobs
from research_engine import broker, runner

from .test_research_engine_engine import simple_spec
from .test_research_engine_runner import inputs

ROOT = Path(__file__).resolve().parents[3]
STEP = timedelta(minutes=5)


def _series(start: datetime, end: datetime, seed: int = 3) -> list[multiseries.Series]:
    rng = random.Random(seed)
    out = []
    for sym, base in (("EURUSD", 1.1), ("USDJPY", 150.0), ("GBPUSD", 1.27), ("USDCHF", 0.9), ("XAGUSD", 23.0)):
        t, p, rows = start, base, []
        while t + STEP <= end:
            p *= 1 + rng.gauss(0, 0.001)
            rows.append((t, p, p * 1.0005, p * 0.9995, p))
            t += STEP
        out.append(multiseries.Series(symbol=sym, timeframe_minutes=5, rows=tuple(rows), source={"server": "SIM"}))
    return out


SPAN = (datetime(2026, 7, 20, tzinfo=UTC), datetime(2026, 8, 8, tzinfo=UTC))


def _file(**over: Any) -> bytes:
    return featurefile.build(over.get("series") or _series(*SPAN), spans=[SPAN], protected_from=jobs.PROTECTED_FROM,
                             source={"server": "SIM"})  # fmt: skip


def _external_strategy() -> tuple[bytes, str]:
    d = simple_spec().model_dump(mode="json", exclude_none=True)
    d["format"] = "techi-strategy/4"
    d["indicators"]["x_usd_ret_z"] = dict(cands.EXTERNAL_INDICATORS_V4["x_usd_ret_z"])
    d["entries"][0]["all"].append({"op": "lt", "left": "x_usd_ret_z", "right": 1.0})
    spec = load(d)
    return json.dumps(spec.model_dump(mode="json", exclude_none=True)).encode(), spec.version_id()


# --------------------------------------------------------------------------- the file: identity, tamper, protection
def test_the_feature_file_is_immutable_and_refuses_tampering_and_protected_data() -> None:
    raw = _file()
    sha = featurefile.sha256(raw)
    header, series = featurefile.parse(raw, expected_sha256=sha, protected_from=jobs.PROTECTED_FROM)
    assert header["feature_set"] == "techi-features-crossasset/1" and set(series) == set(featurefile.REQUIRED)
    assert _file() == raw  # deterministic bytes
    with pytest.raises(featurefile.FeatureFileError, match="features_mismatch"):
        featurefile.parse(raw + b" ", expected_sha256=sha, protected_from=jobs.PROTECTED_FROM)
    doc = json.loads(raw)
    doc["series"]["EURUSD"][10][4] = 9.99  # a changed price, the file re-hashed by an attacker
    forged = featurefile.canonical(doc)
    with pytest.raises(featurefile.FeatureFileError, match="tampered"):
        featurefile.parse(forged, expected_sha256=featurefile.sha256(forged), protected_from=jobs.PROTECTED_FROM)
    late = _series(SPAN[0], datetime(2026, 8, 10, 1, tzinfo=UTC))
    with pytest.raises(featurefile.FeatureFileError, match="protected_period"):
        featurefile.build(late, spans=[(SPAN[0], datetime(2026, 8, 11, tzinfo=UTC))],
                          protected_from=jobs.PROTECTED_FROM, source={})  # fmt: skip
    with pytest.raises(featurefile.FeatureFileError, match="outside_spans"):
        featurefile.build(_series(*SPAN), spans=[(SPAN[0], SPAN[1] - timedelta(days=1))],
                          protected_from=jobs.PROTECTED_FROM, source={})  # fmt: skip
    with pytest.raises(featurefile.FeatureFileError, match="missing_instrument"):
        featurefile.build(_series(*SPAN)[:-1], spans=[SPAN], protected_from=jobs.PROTECTED_FROM, source={})


# --------------------------------------------------------------------------- worker staging and launcher
def test_the_broker_stages_only_the_jobs_own_verified_feature_file(tmp_path: Path) -> None:
    raw = _file()
    sha = featurefile.sha256(raw)
    store, into = tmp_path / "store", tmp_path / "in"
    (store / "features").mkdir(parents=True)
    with pytest.raises(broker.BrokerError, match="missing_input"):
        broker.stage_features(sha, store, into)
    (store / "features" / sha).write_bytes(raw + b"x")
    with pytest.raises(broker.BrokerError, match="input_hash_mismatch"):
        broker.stage_features(sha, store, into)
    (store / "features" / sha).write_bytes(raw)
    into.mkdir()
    broker.stage_features(sha, store, into)
    assert (into / "features.json").read_bytes() == raw
    broker.stage_features(None, store, tmp_path / "none")  # a job without features stages nothing
    assert not (tmp_path / "none").exists()


def test_the_launcher_allows_only_the_optional_feature_file(tmp_path: Path) -> None:
    from .test_research_launcher import Docker, job, request
    from .test_research_launcher import load as load_launcher

    host = load_launcher(ROOT / "deploy" / "host" / "techi-research-launcher", "techi_research_launcher_mi")
    base = tmp_path.resolve()
    for folder in ("work", "requests", "results"):
        (base / folder).mkdir()
    import os

    cfg = host.check_config({"image": "sha256:" + "a" * 64, "uid": os.getuid(), "work_root": str(base / "work"),
                             "requests": str(base / "requests"), "results": str(base / "results"),
                             "limits": {"cpus": 2, "memory_mb": 3072, "pids": 64, "wall_seconds": 900,
                                        "cpu_seconds": 900}})  # fmt: skip
    inputs_dir, output = job(cfg)
    (Path(inputs_dir) / "features.json").write_text("{}")
    docker = Docker()
    body = host.process(cfg, request(cfg, inputs_dir, output), run=docker)
    assert body["returncode"] == 0 and len(docker.calls) == 1
    assert docker.calls[0].count("-v") == 2  # no new mount, the same fixed arguments
    (Path(inputs_dir) / "features2.json").write_text("{}")
    body = host.process(cfg, request(cfg, inputs_dir, output), run=Docker())
    assert body["refused"] == "unexpected_inputs"


# --------------------------------------------------------------------------- sandbox runner
def _job_inputs(strategy: tuple[bytes, str], features: bytes | None) -> dict[str, Any]:
    i = inputs(n=1500)
    i["strategy"], i["job"]["strategy_version"] = strategy
    if features is not None:
        i["job"]["features"] = featurefile.sha256(features)
    return i


def test_the_sandbox_runner_evaluates_external_features_from_the_staged_file() -> None:
    raw = _file()
    i = _job_inputs(_external_strategy(), raw)
    out = runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"], features_raw=raw)
    assert out["features"]["sha256"] == featurefile.sha256(raw)
    assert out["features"]["feature_set"] == "techi-features-crossasset/1"
    assert out["features"]["proxy_format"] == "techi-usd-proxy/2"
    assert set(out["features"]["instruments"]) == set(featurefile.REQUIRED)
    again = runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"], features_raw=raw)
    assert again == out  # reproducible
    plain_price = inputs(n=1500, simple=True)
    base = runner.run_backtest(plain_price["job"], plain_price["strategy"], plain_price["dataset"], plain_price["costs"])
    assert 0 < out["trades"] < base["trades"]  # the external condition really filters entries (147 of 181 here)
    # the same strategy without the file, the file without the job naming it, or a swapped file: refused
    with pytest.raises(runner.RunError, match="features_missing"):
        runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"], features_raw=None)
    plain = _job_inputs(_external_strategy(), None)
    with pytest.raises(runner.RunError, match="features_missing"):
        runner.run_backtest(plain["job"], plain["strategy"], plain["dataset"], plain["costs"])
    with pytest.raises(runner.RunError, match="unexpected_features"):
        runner.run_backtest(plain["job"], plain["strategy"], plain["dataset"], plain["costs"], features_raw=raw)
    other = _file(series=_series(*SPAN, seed=9))
    with pytest.raises(runner.RunError, match="features_mismatch"):
        runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"], features_raw=other)


def test_a_price_only_job_is_byte_identical_and_its_spec_hash_unchanged() -> None:
    i = inputs(n=1500, simple=True)
    spec = jobs.parse_spec(i["job"])
    assert "features" not in jobs.canonical(spec)
    out = runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"])
    assert "features" not in out


def test_the_in_process_broker_runs_the_whole_staged_pipeline(tmp_path: Path) -> None:
    raw = _file()
    i = _job_inputs(_external_strategy(), raw)
    store = tmp_path / "store"
    for sub in ("strategies", "datasets", "costs", "features"):
        (store / sub).mkdir(parents=True)
    (store / "strategies" / f"{i['job']['strategy_version']}.json").write_bytes(i["strategy"])
    (store / "datasets" / i["job"]["dataset"]).write_bytes(i["dataset"])
    (store / "costs" / i["job"]["cost_model"]).write_bytes(i["costs"])
    (store / "features" / featurefile.sha256(raw)).write_bytes(raw)
    spec = jobs.parse_spec(i["job"])
    assert isinstance(spec, jobs.BacktestJob)
    document = broker.execute(spec, store, image=None)
    assert document["result"]["features"]["sha256"] == featurefile.sha256(raw)
    assert runner.result_sha256(document["result"]) == document["result_sha256"]  # sealed
    assert document["result"]["engine_sha256"] == runner.engine_source_sha256()


# --------------------------------------------------------------------------- registry and campaign configuration
def test_the_registry_offers_external_only_with_a_staged_accepted_file() -> None:
    assert registry.option("price_regimes_external", {})["available"] is False
    index = {"features": {"a" * 64: {"feature_set": "techi-features-crossasset/1", "file": "written",
                                     "spans": [["2024-01-01T00:00:00+00:00", "2025-09-25T09:40:00+00:00"]]}}}  # fmt: skip
    assert registry.option("price_regimes_external", index)["available"] is True
    part = {"search": {"start": "2024-01-15T00:00:00Z", "end": "2025-01-01T00:00:00Z"},
            "selection": {"start": "2025-01-01T00:00:00Z", "end": "2025-09-25T00:00:00Z"}}  # fmt: skip
    assert registry.feature_file_for(index, part) == "a" * 64
    assert registry.feature_file_for(index, {**part, "selection": {"end": "2025-09-26T00:00:00Z"}}) is None
    other = {"features": {"b" * 64: {"feature_set": "techi-features-other/1", "file": "written",
                                     "spans": index["features"]["a" * 64]["spans"]}}}  # fmt: skip
    assert registry.option("price_regimes_external", other)["available"] is False


@pytest.mark.skipif("TECHI_RESEARCH_ENGINE_IMAGE" not in __import__("os").environ,
                    reason="set TECHI_RESEARCH_ENGINE_IMAGE=sha256:<digest> to run the job in the sandbox image")  # fmt: skip
def test_the_sandbox_image_runs_the_staged_feature_file_like_the_in_process_runner(tmp_path: Path) -> None:
    """The real sandbox image (network none, read-only, non-root, inputs read-only): the staged features.json is
    verified and evaluated exactly as in process (byte-identical result)."""
    import os

    raw = _file()
    i = _job_inputs(_external_strategy(), raw)
    store = tmp_path / "store"
    for sub in ("strategies", "datasets", "costs", "features"):
        (store / sub).mkdir(parents=True)
    (store / "strategies" / f"{i['job']['strategy_version']}.json").write_bytes(i["strategy"])
    (store / "datasets" / i["job"]["dataset"]).write_bytes(i["dataset"])
    (store / "costs" / i["job"]["cost_model"]).write_bytes(i["costs"])
    (store / "features" / featurefile.sha256(raw)).write_bytes(raw)
    spec = jobs.parse_spec(i["job"])
    assert isinstance(spec, jobs.BacktestJob)
    document = broker.execute(spec, store, image=os.environ["TECHI_RESEARCH_ENGINE_IMAGE"])
    local = runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"], features_raw=raw)
    assert document["result"] == local and document["result"]["features"]["sha256"] == featurefile.sha256(raw)


def test_additive_feature_staging_keeps_every_other_index_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from .test_research_launcher import load as load_module

    stage = load_module(ROOT / "deploy" / "research-worker" / "stage_inputs.py", "stage_inputs_mi")
    raw = _file()
    sha = featurefile.sha256(raw)
    store, folder = tmp_path / "store", tmp_path / "features"
    store.mkdir()
    folder.mkdir()
    (folder / "f.json").write_bytes(raw)
    (folder / "unregistered.json").write_bytes(b"{}")
    before = {"format": "techi-research-store-index/1", "datasets": {"d" * 64: {"key": "ds-x"}},
              "costs": {"c" * 64: {"profile": "cp-0003"}}, "strategies": {"s": {}}, "skipped": []}  # fmt: skip
    (store / "index.json").write_text(json.dumps(before))

    class _Db:
        def __init__(self, *_: Any) -> None: ...
        def session(self) -> Any:
            import contextlib

            return contextlib.nullcontext(None)
        def dispose(self) -> None: ...

    monkeypatch.setattr(stage, "Database", _Db)
    monkeypatch.setattr(stage, "database_url", lambda: "sqlite://")
    monkeypatch.setattr(stage.research_feature_datasets, "registered",
                        lambda _s: {sha: {"key": "fs-x", "feature_set": "techi-features-crossasset/1", "spans": []}})  # fmt: skip
    assert stage.main(["--store", str(store), "--acquisition", str(tmp_path), "--features-dir", str(folder),
                       "--features-only"]) == 0  # fmt: skip
    after = json.loads((store / "index.json").read_text())
    assert {k: v for k, v in after.items() if k != "features"} == before  # nothing else changed
    assert after["features"][sha]["file"] == "written" and (store / "features" / sha).read_bytes() == raw
    assert len(after["features"]) == 1  # the unregistered file is never staged

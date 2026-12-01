"""IRE-5: techi-research-evidence/1 bundles (synthetic fixtures only; no protected or recorded campaign data).

Acceptance (INTEGRATED_RESEARCH_ENGINE.md §6): fixture bundles pass, and every negative test of §5.3 is refused: a
tampered file, a reused nonce, an unknown EX5, an .ini reaching the hold-out, a DEMO key or auth.json inside the
bundle, and backslash entry names.
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from maq_api.research import evidence
from maq_api.research.evidence import Dataset, Engine, EvidenceError, Identity
from research_engine import runner

from .test_research_engine_runner import inputs

REPO = Path(__file__).resolve().parents[3]
AT = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
IMAGE = "sha256:" + "1" * 64
EX5 = "e" * 64
NONCE = "nonce-0123456789abcdef"


# ---------------------------------------------------------------------------- fixtures
def docker_bundle(**kw: Any) -> bytes:
    i = inputs(simple=True)
    result = runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"])
    output = {"result": result, "result_sha256": runner.result_sha256(result)}
    return evidence.build_docker_bundle(i["job"], output, image=IMAGE, instrument="XAUUSD", timeframe="M5",
                                        authorization="synthetic", generated_at=kw.get("at", AT))  # fmt: skip


NATIVE_TRADES = [
    {"trade_id": 1, "side": "buy", "entry_time": "2026-07-01T08:00:00+00:00", "entry_price": 3300.10,
     "exit_time": "2026-07-01T09:00:00+00:00", "exit_price": 3304.50, "volume": 0.1, "stop": 3295.0,
     "target": 3305.0, "entry_reason": "setup_s01", "exit_reason": "target", "gross": 44.0, "commission": -0.7,
     "swap": 0.0, "spread_cost": -2.3, "slippage_cost": -0.4, "net": 40.6, "mfe": 48.0, "mae": -6.0},
    {"trade_id": 2, "side": "sell", "entry_time": "2026-07-02T10:00:00+00:00", "entry_price": 3310.00,
     "exit_time": "2026-07-02T10:40:00+00:00", "exit_price": 3313.20, "volume": 0.1, "stop": 3313.2,
     "target": 3302.0, "entry_reason": "setup_s01", "exit_reason": "stop", "gross": -32.0, "commission": -0.7,
     "swap": 0.0, "spread_cost": -2.3, "slippage_cost": -0.2, "net": -35.2, "mfe": 9.0, "mae": -33.0},
]  # fmt: skip


def native_files(to_date: str = "2026.08.07", **extra: bytes) -> dict[str, bytes]:
    ini = f"[Tester]\nExpert=TechiResearch.ex5\nSymbol=XAUUSD\nPeriod=M5\nFromDate=2026.07.01\nToDate={to_date}\n"
    files = {
        "run.json": json.dumps(
            {"symbol": "XAUUSD", "model": "every tick based on real ticks"}
        ).encode(),
        "deals.csv": b"deal,time,type,volume,price\n1,2026.07.01 08:00,buy,0.1,3300.10\n",
        "report.htm": b"<html><body>synthetic tester report</body></html>",
        "journal.log": b"2026.07.01 08:00:00 synthetic journal line\n",
        "tester.ini": ini.encode(),
        "package_manifest.json": json.dumps({"package_id": "pkg-1", "nonce": NONCE}).encode(),
        "trades.csv": evidence.trades_csv(NATIVE_TRADES),
    }
    files.update(extra)
    return files


def native_bundle(files: dict[str, bytes] | None = None) -> bytes:
    files = files or native_files()
    identity = Identity(package_id="pkg-1", nonce=NONCE, strategy_version="a" * 64,
                        config_sha256=evidence.sha256(files["tester.ini"]), generated_at=AT)  # fmt: skip
    engine = Engine(
        kind="mt5_strategy_tester", terminal_build=4755, ex5_sha256=EX5, tester_model="real ticks"
    )
    dataset = Dataset(sha256="b" * 64, instrument="XAUUSD", timeframe="M5", authorization="synthetic",
                      window_start=datetime(2026, 7, 1, tzinfo=UTC), window_end=datetime(2026, 8, 7, tzinfo=UTC))  # fmt: skip
    return evidence.build_bundle("mt5_native_tester", files, identity, engine, dataset)


def validate_native(data: bytes, **kw: Any) -> evidence.Manifest:
    return evidence.validate(data, issued_nonces=kw.get("issued", frozenset({NONCE})),
                             used_nonces=kw.get("used", frozenset()), ex5_allowlist=kw.get("allow", frozenset({EX5})))  # fmt: skip


def rezip(data: bytes, change: dict[str, bytes | None], *, raw_names: bool = False) -> bytes:
    """The same bundle with entries replaced (None removes); the manifest is NOT resealed (tampering)."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = {n: archive.read(n) for n in archive.namelist()}
    for name, content in change.items():
        if content is None:
            files.pop(name, None)
        else:
            files[name] = content
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


def manifest_of(data: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return dict(json.loads(archive.read("evidence.json")))


# ---------------------------------------------------------------------------- valid bundles
def test_a_docker_engine_bundle_validates_and_binds_job_result_and_trades() -> None:
    data = docker_bundle()
    m = evidence.validate(data)
    assert m.source == "docker_engine" and m.engine.image == IMAGE and m.metrics.trades == 181
    assert m.identity.strategy_version == inputs(simple=True)["job"]["strategy_version"]
    assert m.eligibility.status == "research_trial" and m.eligibility.equivalent_to == []
    assert any("synthetic_data" in x for x in m.eligibility.limitations)
    assert any("costs_in_fill_prices" in x for x in m.eligibility.limitations)
    assert (
        m.metrics.spread_cost is None and m.metrics.mfe_mean is None
    )  # not supported by the engine: not invented
    assert docker_bundle() == data  # deterministic bytes for the same inputs


def test_a_native_tester_bundle_validates_and_is_never_equivalent() -> None:
    m = validate_native(native_bundle())
    assert m.source == "mt5_native_tester" and m.eligibility.status == "native_reference"
    assert m.metrics.trades == 2 and m.metrics.net == pytest.approx(5.4)
    assert m.metrics.profit_factor == pytest.approx(40.6 / 35.2, rel=1e-6)
    assert m.metrics.spread_cost == pytest.approx(-4.6) and m.metrics.mfe_mean == pytest.approx(
        28.5
    )
    assert m.metrics.max_drawdown == pytest.approx(35.2) and m.metrics.exit_reasons == {
        "stop": 1,
        "target": 1,
    }


def test_the_published_schema_is_the_manifest_schema() -> None:
    published = json.loads(
        (REPO / "docs" / "schemas" / "techi-research-evidence-1.schema.json").read_text()
    )
    assert published == evidence.manifest_schema()


# ---------------------------------------------------------------------------- §5.3 negative tests
def test_a_tampered_file_is_refused() -> None:
    data = native_bundle()
    tampered = rezip(data, {"report.htm": b"<html>edited</html>"})
    with pytest.raises(EvidenceError) as refused:
        validate_native(tampered)
    assert refused.value.code == "tampered"


def test_a_reused_nonce_is_refused() -> None:
    with pytest.raises(EvidenceError) as refused:
        validate_native(native_bundle(), used=frozenset({NONCE}))
    assert refused.value.code == "reused_nonce"
    with pytest.raises(EvidenceError, match="unknown_nonce"):
        validate_native(native_bundle(), issued=frozenset())


def test_an_unknown_ex5_is_refused() -> None:
    with pytest.raises(EvidenceError) as refused:
        validate_native(native_bundle(), allow=frozenset({"f" * 64}))
    assert refused.value.code == "unknown_ex5"


@pytest.mark.parametrize("to_date", ["2026.08.10", "2026.08.11", "2026.12.01"])
def test_an_ini_reaching_the_holdout_is_refused(to_date: str) -> None:
    with pytest.raises(EvidenceError) as refused:
        validate_native(native_bundle(native_files(to_date)))
    assert refused.value.code == "holdout_refused"


@pytest.mark.parametrize(
    ("name", "content", "code"),
    [
        ("auth.json", b"{}", "forbidden_file"),
        ("keys/ea.key", b"00", "forbidden_file"),
        ("techi_demo_hmac.bin", b"00", "forbidden_file"),
        ("journal.log", b"-----BEGIN " + b"PRIVATE KEY-----\nabc\n", "forbidden_content"),
        ("run.json", b'{"Password=": "x"}', "forbidden_content"),
    ],
)
def test_a_demo_key_or_auth_json_inside_is_refused(name: str, content: bytes, code: str) -> None:
    with pytest.raises(EvidenceError) as refused:
        validate_native(rezip(native_bundle(), {name: content}))
    assert refused.value.code == code


def test_backslash_entry_names_are_refused() -> None:
    data = rezip(native_bundle(), {"logs\\tester.log": b"x"})
    with pytest.raises(EvidenceError) as refused:
        validate_native(data)
    assert refused.value.code == "backslash_entry"


# ---------------------------------------------------------------------------- further integrity checks
def test_a_changed_manifest_breaks_its_evidence_id() -> None:
    data = native_bundle()
    m = manifest_of(data)
    m["metrics"]["net"] = 999.0
    with pytest.raises(EvidenceError) as refused:
        validate_native(rezip(data, {"evidence.json": json.dumps(m).encode()}))
    assert refused.value.code == "tampered"


def test_unexpected_or_missing_entries_are_refused() -> None:
    for change in ({"extra.txt": b"x"}, {"deals.csv": None}, {"../escape.txt": b"x"}):
        with pytest.raises(EvidenceError) as refused:
            validate_native(rezip(native_bundle(), change))
        assert refused.value.code in {"unexpected_files", "unsafe_entry"}


def test_duplicates_are_detected_even_when_repackaged() -> None:
    first, second = (
        manifest_of(docker_bundle(at=AT)),
        manifest_of(docker_bundle(at=datetime(2026, 12, 2, tzinfo=UTC))),
    )
    assert (
        first["evidence_id"] != second["evidence_id"]
        and first["duplicate_key"] == second["duplicate_key"]
    )
    with pytest.raises(EvidenceError, match="duplicate"):
        evidence.validate(docker_bundle(), known_duplicates=frozenset({first["duplicate_key"]}))


def test_a_trade_or_window_in_the_protected_period_is_refused() -> None:
    late = [dict(NATIVE_TRADES[0], exit_time="2026-08-10T00:05:00+00:00")]
    with pytest.raises(EvidenceError) as refused:
        validate_native(native_bundle(native_files(**{"trades.csv": evidence.trades_csv(late)})))
    assert refused.value.code == "holdout_refused"
    identity = Identity(
        job_spec_sha256="c" * 64, strategy_version="a" * 64, config_sha256="d" * 64, generated_at=AT
    )
    dataset = Dataset(sha256="b" * 64, instrument="XAUUSD", timeframe="M5", authorization="synthetic",
                      window_start=datetime(2026, 8, 1, tzinfo=UTC), window_end=datetime(2026, 8, 11, tzinfo=UTC))  # fmt: skip
    with pytest.raises(EvidenceError, match="holdout_refused"):
        evidence.build_bundle("docker_engine", {"trades.csv": evidence.trades_csv([])}, identity,
                              Engine(kind="techi_research_engine", image=IMAGE, engine_sha256="e" * 64), dataset)  # fmt: skip


def test_docker_result_trade_list_and_trades_csv_must_agree() -> None:
    data = docker_bundle()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        output = json.loads(archive.read("result.json"))
    output["result"]["trade_list"][0]["net"] = 1e6  # edited trade inside result.json
    with pytest.raises(EvidenceError) as refused:
        evidence.validate(rezip(data, {"result.json": json.dumps(output).encode()}))
    assert refused.value.code == "tampered"


def test_strict_json_and_size_guards() -> None:
    data = native_bundle()
    with pytest.raises(EvidenceError, match="invalid_json"):
        validate_native(rezip(data, {"evidence.json": b'{"format": "a", "format": "b"}'}))
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("evidence.json", b"0" * 5_000_000)
    with pytest.raises(EvidenceError, match="compression_ratio"):
        evidence.validate(bomb.getvalue())

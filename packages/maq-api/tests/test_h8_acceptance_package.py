"""H8 Rev3 acceptance package (tools/mt5/research/make_acceptance_package.py): the 2026 functional window is allowed by
the span register, stays clear of the protected hold-out, is part of the package identity, and changes nothing but the
tester dates against the frozen semantics (specs, presets, MQL5 sources, expected outcomes)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import zipfile
from datetime import date, timedelta
from pathlib import Path

from maq_api.research import native_interpreter as interp
from maq_api.research import windows_package as wp
from maq_api.research.jobs import PROTECTED_FROM

ROOT = Path(__file__).resolve().parents[3]
TOOL = ROOT / "tools/mt5/research/make_acceptance_package.py"


def _tool():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("make_acceptance_package", TOOL)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


REV2_MATRIX = {
    "A1": ("completed", None),
    "A2": ("completed", None),
    "A3": ("completed", None),
    "A4": ("refused", "unsupported:format"),
    "A5": ("refused", "unsupported:risk.on_daily_loss"),
    "A6": ("refused", "spec_sha256_mismatch"),
    "A7": ("refused", "period_mismatch"),
    "A8": ("completed", None),
    "A9": ("completed", None),
    "A10": ("refused", "session_inputs_missing"),
    "A11": ("refused", "unsupported:risk.daily_loss_basis"),
}


def test_rev3_window_is_allowed_and_clear_of_the_holdout() -> None:
    m = _tool()
    assert (date(2026, 5, 1), date(2026, 8, 1)) == m.WINDOW
    assert wp.tester_span_problem(*m.WINDOW) is None
    assert m.WINDOW[1] <= date(
        2026, 8, 8
    )  # windows_package: ToDate + 1 day + 12 h <= the hold-out boundary
    assert m.WINDOW[1] + timedelta(days=1) < PROTECTED_FROM.date()


def test_package_identity_carries_the_window_and_only_the_dates_differ(tmp_path: Path) -> None:
    m = _tool()
    m.build(tmp_path)
    zips = sorted(tmp_path.glob("h8-native-acceptance-*.zip"))
    assert len(zips) == 1 and zips[0].name.endswith("-w20260501-20260801.zip")
    z = zipfile.ZipFile(zips[0])
    expected = json.loads(z.read("expected.json"))
    assert expected["window"] == ["2026-05-01", "2026-08-01"]
    assert len(expected["runs"]) == 11
    for run in expected["runs"]:
        ini = z.read(f"runs/{run['run']}/tester.ini").decode()
        assert "FromDate=2026.05.01" in ini and "ToDate=2026.08.01" in ini and "Model=4" in ini
        assert "Login=" not in ini and "Password" not in ini and "AllowLiveTrading=0" in ini
    # only the dates differ from Rev2: the same MQL5 sources (same EX5), spec files and outcome matrix
    assert {n: z.read(n) for n in z.namelist() if n.startswith("MQL5/")} == {
        f"MQL5/{rel}": data for rel, data in interp.source_files().items()
    }
    assert (
        expected["source_tree"]
        == "93d1af0ed2dd83f63fcca3577e4dc8bdae3c81f3113bf688f3f200ed5268e092"
    )
    for run in expected["runs"]:
        assert (
            hashlib.sha256(z.read(f"runs/{run['run']}/spec.json")).hexdigest()
            == run["spec_file_sha256"]
        )
    assert {r["run"]: (r["status"], r["refusal"]) for r in expected["runs"]} == REV2_MATRIX
    readme = z.read("README.txt").decode("ascii")
    assert "Data window 2026-05-01 .. 2026-08-01 (ToDate exclusive" in readme
    assert not any(t in readme for t in ("{from}", "{to}", "{tree}"))
    assert "xauusd-factory-oos" in m.DATA_REFERENCE
    second = tmp_path / "again"
    m.build(second)
    again = sorted(second.glob("h8-native-acceptance-*.zip"))
    assert again and again[0].read_bytes() == zips[0].read_bytes()  # deterministic

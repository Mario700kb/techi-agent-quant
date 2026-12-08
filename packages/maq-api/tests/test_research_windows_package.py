"""IRE-4: manual Windows research package, collector and seal into techi-research-evidence/1 (synthetic only)."""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from maq_api.research import evidence
from maq_api.research import windows_package as wp

EX5 = b"MQL5-EX5 synthetic research expert " * 32
ALLOW = frozenset({evidence.sha256(EX5)})
NONCE = "synthetic-nonce-ire4-0000000001"
CREATED = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
NEWS = b'{"format":"synthetic-calendar","events":[]}\n'
SPEC: dict[str, Any] = {
    "package_id": "ire4-synthetic-001",
    "expert_path": "TechiScalpResearch\\TechiScalpResearchEA.ex5",
    "symbol": "XAUUSD",
    "period": "M1",
    "model": 4,
    "from_date": "2025-01-02",
    "to_date": "2025-07-31",
    "deposit": 10000,
    "currency": "USD",
    "leverage": 100,
    "inputs": {"InpStrategy": "TX-XAU-M1-S01-MOM", "InpRiskPerTrade": 0.0025, "InpLedgerAllBars": False,
               "InpEvaluationStart": 1735776000},
    "data_files": {"news.json": {"install_as": "techi_research\\news.json", "sha256": evidence.sha256(NEWS)}},
    "strategy_version": "a" * 64,
    "cost_model_sha256": "b" * 64,
    "data_authorization": "synthetic",
    "data_reference": "synthetic fixture IRE-4",
    "revision": 2,
}  # fmt: skip
EA_TRADES = (
    b"trade,dir,signal_bar_server,entry_time_server,entry_utc,requested_price,entry_price,volume,sl,tp,"
    b"initial_risk_points,spread_points_at_entry,exit_time_server,exit_utc,exit_price,exit_reason,mgmt_state,"
    b"bars_held,native_profit,native_commission,native_swap,native_net,research_commission,research_net,"
    b"risk_money_planned,position_id\n"
    b"1,BUY,0,0,2025-03-03T10:01:00Z,2900.10,2900.12,0.10,2898.00,2904.00,212,12,0,2025-03-03T10:40:00Z,"
    b"2904.00,TP,0,39,38.80,-0.70,0.00,38.10,-0.70,38.10,25.00,11\n"
    b"2,SELL,0,0,2025-05-06T14:00:00Z,3300.00,3299.95,0.10,3302.00,3296.00,205,15,0,2025-05-06T14:20:00Z,"
    b"3302.00,SL,0,20,-20.50,-0.70,0.00,-21.20,-0.70,-21.20,25.00,12\n"
)
DEALS = (
    b"ticket,order,position_id,time_server,time_utc,time_msc,type,entry,volume,price,commission,swap,profit,fee,"
    b"magic,reason,symbol,comment\n"
    b"2,2,11,0,2025-03-03T10:01:00Z,0,BUY,IN,0.10,2900.12,-0.35,0,0,0,75000001,EXPERT,XAUUSD,\n"
    b"3,3,11,0,2025-03-03T10:40:00Z,0,SELL,OUT,0.10,2904.00,-0.35,0,38.80,0,75000001,TP,XAUUSD,\n"
)


def run_json(**data: Any) -> bytes:
    body = {"ledger_format": "techi-research-ledger/2", "holdout_boundary_reached": False,
            "data": {"first_m1_bar_utc": "2024-12-20T00:00:00Z", "first_tick_utc": "2025-01-02T01:00:00Z",
                     "last_tick_utc": "2025-07-31T20:59:00Z", **data}}  # fmt: skip
    return json.dumps(body).encode()


def journal(build: int = 4755, extra: str = "") -> bytes:
    text = (f"MetaTester 5 x64 build {build} started\r\nTechiScalpResearchEA (XAUUSD,M1) testing started\r\n"
            f"{extra}final balance 10016.90 USD\r\n")  # fmt: skip
    return b"\xff\xfe" + text.encode("utf-16-le")


def spec(**changes: Any) -> wp.PackageSpec:
    return wp.PackageSpec.model_validate({**SPEC, **changes})


def package(**changes: Any) -> bytes:
    return wp.build_package(spec(**changes), EX5, ex5_allowlist=ALLOW, data_files={"news.json": NEWS},
                            nonce=NONCE, created_at=CREATED)  # fmt: skip


def unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {info.filename: archive.read(info) for info in archive.infolist()}


def rezip(files: dict[str, bytes], sums: bool = True) -> bytes:
    if sums and wp.SUMS in files:
        files = {**files, wp.SUMS: wp._sums({k: v for k, v in files.items() if k != wp.SUMS})}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


def collection(pkg: bytes, *, drop: tuple[str, ...] = (), items: dict[str, bytes] | None = None,
               terminal: Any = 4755, expert: str = "match", meta: dict[str, Any] | None = None,
               sums: bool = True) -> bytes:  # fmt: skip
    """What Collect-TechiEvidence.ps1 writes, built in Python for the tests."""
    p = unzip(pkg)
    found: dict[str, bytes] = {
        "run.json": run_json(), "deals.csv": DEALS, "ea_trades.csv": EA_TRADES,
        "report.htm": b"<html><body>Strategy Tester Report synthetic</body></html>",
        "journal.log": journal(), "tester.log": journal(), "tester.ini": p["tester.ini"],
        "expert.set": p["techi_ire4-synthetic-001.set"], wp.PACKAGE_MANIFEST: p[wp.PACKAGE_MANIFEST],
        "equity.csv": b"time_server,time_utc,event,balance,equity\n",
        **(items or {}),
    }  # fmt: skip
    for name in drop:
        found.pop(name)
    names = list(wp.REQUIRED_ITEMS) + list(wp.OPTIONAL_ITEMS)
    records = {
        n: ({"status": "captured", "required": n in wp.REQUIRED_ITEMS, "source": n, "sha256": evidence.sha256(found[n]),
             "bytes": len(found[n]), "note": None} if n in found else
            {"status": "missing", "required": n in wp.REQUIRED_ITEMS, "source": n, "sha256": None, "bytes": None,
             "note": "not found"})
        for n in names
    }  # fmt: skip
    body = {
        "format": wp.COLLECTION_FORMAT, "package_id": "ire4-synthetic-001", "nonce": NONCE,
        "collected_at": "2026-12-01T13:00:00Z", "collector_sha256": evidence.sha256(p[wp.COLLECTOR]),
        "powershell_version": "5.1.19041.5007", "run_id": "S01_20261201", "items": records,
        "terminal": {"build": terminal, "source": "journal.log"},
        "expert": {"status": expert, "sha256": evidence.sha256(EX5) if expert == "match" else "c" * 64},
        "preset": {"status": "match", "sha256": evidence.sha256(p["techi_ire4-synthetic-001.set"])},
        "history": [{"path": "bases/ICMarketsSC-Demo/history/XAUUSD/2025.hcc", "bytes": 1234, "sha256": "d" * 64},
                    {"path": "bases/ICMarketsSC-Demo/ticks/XAUUSD/202503.tkc", "bytes": 5678, "sha256": "e" * 64}],
        "missing": [],
        **(meta or {}),
    }  # fmt: skip
    files = {**found, "collection.json": json.dumps(body, indent=2).encode()}
    files[wp.SUMS] = wp._sums(files)
    return rezip(files, sums=sums)


def refused(code: str, error: pytest.ExceptionInfo[Any]) -> None:
    assert error.value.code == code, str(error.value)


# ---------------------------------------------------------------------------- package
class TestPackage:
    def test_build_is_deterministic_and_passes_the_checker(self) -> None:
        a, b = package(), package()
        assert a == b
        manifest = wp.check_package(a, ex5_allowlist=ALLOW)
        assert manifest["nonce"] == NONCE and manifest["ex5_sha256"] == evidence.sha256(EX5)
        files = unzip(a)
        assert set(files) == {"tester.ini", "techi_ire4-synthetic-001.set", "expert/TechiScalpResearchEA.ex5",
                              wp.COLLECTOR, "README.txt", "files/news.json", wp.PACKAGE_MANIFEST, wp.SUMS}  # fmt: skip
        assert manifest["files"]["expert/TechiScalpResearchEA.ex5"]["install_as"] == (
            "MQL5\\Experts\\TechiScalpResearch\\TechiScalpResearchEA.ex5"
        )
        assert set(manifest["expected_evidence"]) >= set(wp.REQUIRED_ITEMS) | {
            "terminal_build",
            "history",
        }

    def test_the_tester_ini_is_local_only_with_no_login(self) -> None:
        ini = unzip(package())["tester.ini"].decode("ascii")
        for line in ("UseLocal=1", "UseRemote=0", "UseCloud=0", "Optimization=0", "ForwardMode=0",
                     "AllowLiveTrading=0", "AllowDllImport=0", "ToDate=2025.07.31", "Model=4"):  # fmt: skip
            assert line + "\r\n" in ini
        assert "[Common]" not in ini and not re.search(r"(?i)login|password|server=", ini)

    def test_revision_2_closes_the_terminal_and_tells_the_operator_to_create_reports(self) -> None:
        files = unzip(package())
        assert "ShutdownTerminal=1\r\n" in files["tester.ini"].decode("ascii")
        assert "Report=reports\\techi_ire4-synthetic-001\r\n" in files["tester.ini"].decode("ascii")
        text = files["README.txt"].decode("ascii")
        assert "create the folder 'reports'" in text and "-Preflight" in text
        assert "reports\\techi_ire4-synthetic-001.htm" in text and "revision 2" in text

    def test_the_collector_is_pinned_to_its_released_revision(self) -> None:
        assert evidence.sha256(wp.collector()) == wp.RELEASED_COLLECTORS[wp.CURRENT_REVISION]
        assert len(set(wp.RELEASED_COLLECTORS.values())) == len(wp.RELEASED_COLLECTORS)

    def test_revision_1_is_checked_but_never_built(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with pytest.raises(wp.PackageError) as error:
            package(revision=1)
        refused("old_revision", error)
        # a revision 1 package (as issued for ire7-s01-todate-001) keeps passing the checker
        monkeypatch.setattr(wp, "CURRENT_REVISION", 1)
        monkeypatch.setattr(
            wp, "RELEASED_COLLECTORS", {1: evidence.sha256(wp.collector()), 2: "f" * 64}
        )
        old = package(revision=1)
        files = unzip(old)
        assert "ShutdownTerminal=0\r\n" in files["tester.ini"].decode("ascii")
        assert "-Preflight" not in files["README.txt"].decode("ascii")
        monkeypatch.setattr(wp, "CURRENT_REVISION", 2)
        assert wp.check_package(old, ex5_allowlist=ALLOW)["package_id"] == "ire4-synthetic-001"
        # the revision 2 collector inside a revision 1 package is refused
        monkeypatch.setattr(
            wp, "RELEASED_COLLECTORS", {1: "f" * 64, 2: evidence.sha256(wp.collector())}
        )
        with pytest.raises(wp.PackageError) as error:
            wp.check_package(old, ex5_allowlist=ALLOW)
        refused("tampered", error)

    def test_a_changed_collector_cannot_be_built_without_a_new_revision(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(wp, "collector", lambda: b"# edited collector\r\n")
        with pytest.raises(wp.PackageError) as error:
            package()
        refused("collector_changed", error)

    def test_the_preset_is_utf16_with_plain_values(self) -> None:
        data = unzip(package())["techi_ire4-synthetic-001.set"]
        text = data[2:].decode("utf-16-le")
        assert data.startswith(b"\xff\xfe") and "InpLedgerAllBars=false\r\n" in text
        assert "InpRiskPerTrade=0.0025\r\n" in text and "||" not in text

    @pytest.mark.parametrize("to_date", ["2026-08-09", "2026-08-10", "2026-12-01"])
    def test_a_to_date_reaching_the_holdout_is_refused(self, to_date: str) -> None:
        with pytest.raises(ValidationError, match="protected window"):
            spec(to_date=to_date)
        assert spec(to_date="2026-08-08").to_date == date(2026, 8, 8) == wp.LATEST_TO_DATE

    @pytest.mark.parametrize(
        "from_date",
        [
            "2022-06-01",
            "2023-12-15",
            "2024-01-01",
            "2024-01-02",
            "2024-01-08",
            "2021-12-31",
            "2017-06-01",
        ],
    )
    def test_a_tester_window_on_validation_or_unclassified_data_is_refused(
        self, from_date: str
    ) -> None:
        """H1-D1 G8: the tester window, widened by the EA warm-up margin (7 days) and the server-offset range, lies in
        development spans only: a native IS run never reads V bars as warm-up."""
        with pytest.raises(ValidationError, match="span register"):
            spec(from_date=from_date)
        assert spec(from_date="2024-01-09").from_date == date(2024, 1, 9)

    @pytest.mark.parametrize(
        "change",
        [
            {"inputs": {"InpPassword": "x"}},
            {"inputs": {"InpAccountLogin": 1}},
            {"inputs": {"InpNote": "1\r\n[Common]\r\nLogin=1"}},
            {"inputs": {"InpX": "a=b;c"}},
            {
                "data_files": {
                    "news.json": {"install_as": "..\\..\\terminal64.exe", "sha256": "0" * 64}
                }
            },
            {
                "data_files": {
                    "auth.key": {"install_as": "techi_research\\auth.key", "sha256": "0" * 64}
                }
            },
            {"command": "cmd /c calc"},
            {"model": 3},
            {"from_date": "2025-08-01"},
            {"revision": 3},
        ],
    )
    def test_the_spec_is_closed(self, change: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            spec(**change)

    def test_an_unknown_ex5_or_a_credential_file_is_refused_at_build(self) -> None:
        with pytest.raises(wp.PackageError) as error:
            wp.build_package(
                spec(), EX5 + b"x", ex5_allowlist=ALLOW, data_files={"news.json": NEWS}, nonce=NONCE
            )
        refused("unknown_ex5", error)
        marker = b"-----BEGIN " + b"PRIVATE KEY-----"
        bad = {
            "news.json": {
                "install_as": "techi_research\\news.json",
                "sha256": evidence.sha256(marker),
            }
        }
        with pytest.raises(wp.PackageError) as error:
            wp.build_package(spec(data_files=bad), EX5, ex5_allowlist=ALLOW, data_files={"news.json": marker},
                             nonce=NONCE)  # fmt: skip
        refused("forbidden_content", error)
        with pytest.raises(wp.PackageError) as error:
            wp.build_package(
                spec(), EX5, ex5_allowlist=ALLOW, data_files={"news.json": b"{}"}, nonce=NONCE
            )
        refused("data_files", error)

    def test_a_package_built_under_another_allow_list_is_refused(self) -> None:
        with pytest.raises(wp.PackageError) as error:
            wp.check_package(package(), ex5_allowlist=frozenset({"f" * 64}))
        refused("unknown_ex5", error)


def resealed(mutate: Any) -> bytes:
    """A package whose files were changed AND whose manifest and SHA256SUMS were recomputed to match."""
    files = unzip(package())
    mutate(files)
    manifest = json.loads(files[wp.PACKAGE_MANIFEST])
    for name, entry in manifest["files"].items():
        if name in files:
            entry.update(sha256=evidence.sha256(files[name]), bytes=len(files[name]))
    files[wp.PACKAGE_MANIFEST] = json.dumps(manifest, indent=1, sort_keys=True).encode() + b"\n"
    return rezip(files)


class TestPackageChecker:
    @pytest.mark.parametrize(
        ("mutate", "code"),
        [
            (
                lambda f: f.update(
                    {"tester.ini": f["tester.ini"].replace(b"UseCloud=0", b"UseCloud=1")}
                ),
                "tampered",
            ),
            (
                lambda f: f.update({"tester.ini": f["tester.ini"] + b"[Common]\r\nLogin=1\r\n"}),
                "tampered",
            ),
            (
                lambda f: f.update(
                    {wp.COLLECTOR: f[wp.COLLECTOR] + b"\r\nInvoke-Expression $x\r\n"}
                ),
                "tampered",
            ),
            (lambda f: f.update({"README.txt": b"run setup.exe"}), "tampered"),
            (lambda f: f.update({"files/news.json": b"{}"}), "tampered"),
        ],
    )
    def test_a_changed_generated_file_is_refused_even_with_matching_hashes(
        self, mutate: Any, code: str
    ) -> None:
        with pytest.raises(wp.PackageError) as error:
            wp.check_package(resealed(mutate), ex5_allowlist=ALLOW)
        refused(code, error)

    def test_a_changed_file_without_new_hashes_is_refused(self) -> None:
        files = unzip(package())
        files["tester.ini"] = files["tester.ini"].replace(b"Model=4", b"Model=1")
        with pytest.raises(wp.PackageError) as error:
            wp.check_package(rezip(files, sums=False), ex5_allowlist=ALLOW)
        refused("tampered", error)

    def test_a_swapped_ex5_is_refused(self) -> None:
        files = unzip(package())
        files["expert/TechiScalpResearchEA.ex5"] = EX5 + b"!"
        with pytest.raises(wp.PackageError) as error:
            wp.check_package(rezip(files), ex5_allowlist=ALLOW | {evidence.sha256(EX5 + b"!")})
        refused("tampered", error)

    @pytest.mark.parametrize(
        ("name", "content", "code"),
        [
            ("auth.json", b"{}", "forbidden_file"),
            ("demo/ea.key", b"00", "forbidden_file"),
            ("hmac_key.txt", b"00", "forbidden_file"),
            ("tools\\run.ps1", b"x", "backslash_entry"),
            ("../evil.ps1", b"x", "unsafe_entry"),
            ("C:/Windows/evil.dll", b"x", "unsafe_entry"),
            ("extra.ps1", b"Start-Process calc", "unexpected_files"),
            ("notes.txt", b"Password=hunter2", "forbidden_content"),
        ],
    )
    def test_prohibited_and_unsafe_entries_are_refused(
        self, name: str, content: bytes, code: str
    ) -> None:
        files = {**unzip(package()), name: content}
        with pytest.raises(wp.PackageError) as error:
            wp.check_package(rezip(files), ex5_allowlist=ALLOW)
        refused(code, error)

    def test_a_manifest_spec_reaching_the_holdout_is_refused(self) -> None:
        files = unzip(package())
        manifest = json.loads(files[wp.PACKAGE_MANIFEST])
        manifest["spec"]["to_date"] = "2026-08-12"
        files[wp.PACKAGE_MANIFEST] = json.dumps(manifest).encode()
        with pytest.raises(wp.PackageError) as error:
            wp.check_package(rezip(files), ex5_allowlist=ALLOW)
        refused("invalid_spec", error)


# ---------------------------------------------------------------------------- seal
GEN = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)


def seal(coll: bytes, pkg: bytes | None = None) -> tuple[bytes, dict[str, Any]]:
    return wp.seal_collection(coll, pkg or package(), ex5_allowlist=ALLOW, generated_at=GEN)


class TestSeal:
    def test_a_complete_collection_seals_a_valid_native_bundle(self) -> None:
        pkg = package()
        bundle, report = seal(collection(pkg), pkg)
        manifest = evidence.validate(bundle, issued_nonces=frozenset({NONCE}), ex5_allowlist=ALLOW)
        assert (
            manifest.source == "mt5_native_tester"
            and manifest.eligibility.status == "native_reference"
        )
        assert manifest.eligibility.equivalent_to == []  # never equivalent to Docker evidence
        assert (
            manifest.engine.terminal_build == 4755
            and manifest.engine.tester_model == "every_tick_real"
        )
        assert manifest.identity.config_sha256 == evidence.sha256(unzip(pkg)["tester.ini"])
        assert manifest.dataset.window_end == datetime(2025, 8, 1, tzinfo=UTC)
        assert manifest.metrics.trades == 2 and manifest.metrics.net == pytest.approx(16.9)
        assert (
            manifest.metrics.mfe_mean is None and manifest.metrics.spread_cost is None
        )  # not reported, not invented
        rows = evidence.read_trades(unzip(bundle)[evidence.TRADES])
        assert rows[0]["entry_reason"] == "" and rows[0]["exit_reason"] == "TP"
        assert report["missing_optional"] == ["decisions.csv", "equity_samples.csv"]
        assert report["not_carried"] == ["equity.csv", "expert.set", "tester.log"]
        assert seal(collection(pkg), pkg)[0] == bundle  # deterministic
        with pytest.raises(evidence.EvidenceError) as error:  # the A4 importer refuses it twice
            evidence.validate(bundle, issued_nonces=frozenset({NONCE}), used_nonces=frozenset({NONCE}),
                              ex5_allowlist=ALLOW)  # fmt: skip
        refused("reused_nonce", error)

    @pytest.mark.parametrize(
        ("kwargs", "listed"),
        [
            ({"drop": ("report.htm",)}, "report.htm"),
            ({"drop": ("deals.csv", "journal.log")}, "deals.csv, journal.log"),
            ({"terminal": None}, "terminal_build"),
            ({"expert": "mismatch"}, "expert_match"),
            ({"meta": {"history": []}}, "history"),
        ],
    )
    def test_missing_evidence_is_listed_and_nothing_is_sealed(
        self, kwargs: dict[str, Any], listed: str
    ) -> None:
        pkg = package()
        with pytest.raises(evidence.EvidenceError) as error:
            seal(collection(pkg, **kwargs), pkg)
        refused("missing_evidence", error)
        assert listed in str(error.value)

    @pytest.mark.parametrize(
        ("items", "code"),
        [
            ({"deals.csv": DEALS + b"4,4,13,0,2026-08-10T00:05:00Z,0,BUY,IN,0.1,1,0,0,0,0,1,X,XAUUSD,\n"},
             "holdout_refused"),
            ({"run.json": run_json(last_tick_utc="2026-08-10T00:00:00Z")}, "holdout_refused"),
            ({"run.json": run_json(first_m1_bar_utc="2026-09-01T00:00:00Z")}, "holdout_refused"),
            ({"run.json": run_json(first_m1_bar_utc="2023-12-20T00:00:00Z")}, "v_span_refused"),  # H1-D1 G8 warm-up
            ({"run.json": run_json(first_m1_bar_utc="2017-12-20T00:00:00Z")}, "u_span_refused"),
            ({"run.json": json.dumps({"holdout_boundary_reached": True, "data": {"last_tick_utc": "2025-07-31T20:00:00Z"}}).encode()},
             "holdout_refused"),
            ({"run.json": json.dumps({"data": {}}).encode()}, "missing_evidence"),
            ({"ea_trades.csv": EA_TRADES.replace(b"2025-05-06T14:20:00Z", b"2026-08-10T01:00:00Z")}, "holdout_refused"),
            ({"journal.log": journal(build=4620)}, "tampered"),
            ({"journal.log": journal(extra="Pass" + "word=hunter2\r\n")}, "forbidden_content"),
            ({"tester.ini": b"[Tester]\r\nToDate=2025.07.31\r\n"}, "tampered"),
            ({"expert.set": b"\xff\xfe"}, "tampered"),
            ({"ea_trades.csv": b"ticket,profit\n1,2\n"}, "invalid_trades"),
        ],
    )  # fmt: skip
    def test_a_bad_collection_is_refused(self, items: dict[str, bytes], code: str) -> None:
        pkg = package()
        with pytest.raises(evidence.EvidenceError) as error:
            seal(collection(pkg, items=items), pkg)
        refused(code, error)

    @pytest.mark.parametrize(
        ("meta", "code"),
        [
            ({"nonce": "another-nonce-0000000000001"}, "tampered"),
            ({"package_id": "another"}, "tampered"),
            ({"collector_sha256": "0" * 64}, "tampered"),
            ({"format": "techi-other/1"}, "invalid_collection"),
            ({"history": [{"path": "bases/X/history/EURUSD/2025.hcc", "bytes": 1, "sha256": "d" * 64}]},
             "unauthorized_data"),
            ({"history": [{"path": "C:/Users/op/2025.hcc", "bytes": 1, "sha256": "d" * 64}]}, "invalid_collection"),
        ],
    )  # fmt: skip
    def test_a_collection_bound_to_something_else_is_refused(
        self, meta: dict[str, Any], code: str
    ) -> None:
        pkg = package()
        with pytest.raises(evidence.EvidenceError) as error:
            seal(collection(pkg, meta=meta), pkg)
        refused(code, error)

    def test_tampered_or_unsafe_collection_archives_are_refused(self) -> None:
        pkg = package()
        files = unzip(collection(pkg))
        changed = {**files, "report.htm": b"<html>edited</html>"}
        with pytest.raises(evidence.EvidenceError) as error:
            seal(rezip(changed, sums=False), pkg)
        refused("tampered", error)
        with pytest.raises(evidence.EvidenceError) as error:  # entries re-hashed in SHA256SUMS only
            seal(rezip(changed), pkg)
        refused("tampered", error)
        # PowerShell 5.1 Compress-Archive writes backslash entry names: refused, never "fixed"
        with pytest.raises(evidence.EvidenceError) as error:
            seal(
                rezip(
                    {"logs\\journal.log" if k == "journal.log" else k: v for k, v in files.items()}
                ),
                pkg,
            )
        refused("backslash_entry", error)
        for name, code in (("accounts.dat", "unexpected_files"), ("auth.json", "forbidden_file")):
            with pytest.raises(evidence.EvidenceError) as error:
                seal(rezip({**files, name: b"x"}), pkg)
            refused(code, error)

    def test_sha256sums_in_the_collector_order_is_accepted_and_every_line_is_bound(self) -> None:
        # Collect-TechiEvidence.ps1 writes SHA256SUMS in its own entry order, not sorted (IRE-7 attempt 002)
        files = unzip(collection(package()))
        lines = files[wp.SUMS].decode().splitlines(keepends=True)
        files[wp.SUMS] = "".join(reversed(lines)).encode()
        _bundle, report = seal(rezip(files, sums=False))
        assert report["evidence_id"]
        name = lines[0].split("  ", 1)[1].strip()
        bad = {
            "missing": "".join(lines[1:]),
            "duplicate": "".join(lines + lines[:1]),
            "extra": "".join(lines) + "0" * 64 + "  extra.txt\n",
            "wrong": "".join(lines).replace(lines[0][:64], "0" * 64, 1),
            "crlf": "".join(lines).replace("\n", "\r\n"),
            "no_newline": "".join(lines).rstrip("\n"),
            "one_space": "".join(lines).replace("  ", " ", 1),
        }
        for case, text in bad.items():
            with pytest.raises(evidence.EvidenceError) as error:
                seal(rezip({**files, wp.SUMS: text.encode()}, sums=False))
            assert error.value.code == "tampered", (case, name)

    def test_the_seal_needs_the_issued_package(self) -> None:
        other = package(package_id="ire4-synthetic-002")
        with pytest.raises(evidence.EvidenceError) as error:
            seal(collection(package()), other)
        refused("tampered", error)


# ---------------------------------------------------------------------------- collector lint (PowerShell 5.1)
SCRIPT = wp.COLLECTOR_PATH.read_text(encoding="ascii")
CODE = "\n".join(line.split("#", 1)[0] if not line.lstrip().startswith("#Requires") else line
                 for line in re.sub(r"<#.*?#>", "", SCRIPT, flags=re.S).splitlines())  # fmt: skip


class TestCollectorLint:
    def test_ascii_and_powershell_51_header(self) -> None:
        assert wp.COLLECTOR_PATH.read_bytes().isascii()  # 5.1 reads a BOM-less script as ANSI
        assert SCRIPT.startswith("#Requires -Version 5.1\n")
        assert "Set-StrictMode -Version 2.0" in CODE and "$ErrorActionPreference = 'Stop'" in CODE

    @pytest.mark.parametrize(
        "token",
        [
            "Invoke-WebRequest", "Invoke-RestMethod", "Net.WebClient", "DownloadString", "Start-BitsTransfer",
            "Invoke-Expression", "iex ", "Start-Process", "Invoke-Command", "New-PSSession", "Enter-PSSession",
            "Sockets", "TcpClient", "HttpClient", "Set-ItemProperty", "New-ItemProperty", "Remove-Item",
            "Move-Item", "Copy-Item", "Set-Content", "Out-File", "Add-Content", "New-Item", "Compress-Archive",
            "Expand-Archive", "common.ini", "accounts.dat", "Set-ExecutionPolicy", "Unblock-File", "cmd.exe",
            "[scriptblock]", "Register-ScheduledTask", "schtasks", "reg ", "Add-Type -TypeDefinition",
            "Password=", "PRIVATE KEY", "techi_demo", "auth_token",
        ],
    )  # fmt: skip
    def test_no_network_execution_write_or_credential_token(self, token: str) -> None:
        assert token.lower() not in CODE.lower()

    @pytest.mark.parametrize("pattern", [r"\?\?", r"\?\.", r"&&", r"\|\|", r"-Parallel", r"-AsHashtable",
                                         r"ConvertFrom-Json\s+-Depth", r"\bclean\s*\{", r"::new\("])  # fmt: skip
    def test_no_powershell_7_only_syntax(self, pattern: str) -> None:
        assert not re.search(pattern, CODE)

    def test_only_the_evidence_zip_is_written_with_forward_slash_names(self) -> None:
        assert (
            CODE.count("[System.IO.File]::Open(") == 1 and "[System.IO.FileMode]::CreateNew" in CODE
        )
        assert "ZipArchiveMode]::Create" in CODE and "WriteAll" not in CODE
        names = set(re.findall(r"Add-Evidence '([^']+)'", CODE)) | set(
            re.findall(r"@\('([a-z_]+\.(?:json|csv))', '[a-z_]+\.(?:json|csv)'", CODE)
        )
        assert names == set(wp.REQUIRED_ITEMS) | set(wp.OPTIONAL_ITEMS)
        assert f"'{wp.COLLECTION_FORMAT}'" in CODE and f"'{wp.PACKAGE_FORMAT}'" in CODE

    def test_files_are_read_shared_and_read_only(self) -> None:
        # MT5 holds its logs open while it runs: Get-FileHash / ReadAll* would fail on them (IRE-7 attempt 1)
        assert "Get-FileHash" not in CODE and "ReadAll" not in CODE
        assert (
            "[System.IO.FileAccess]::Read," in CODE and "[System.IO.FileShare]::ReadWrite" in CODE
        )
        assert CODE.count("New-Object System.IO.FileStream(") == 1

    def test_it_refuses_while_mt5_runs_and_has_a_read_only_preflight(self) -> None:
        assert "Get-Process -Name 'terminal64', 'metatester64'" in CODE
        assert "Stop-Process" not in CODE and ".Kill(" not in CODE
        assert "[switch]$Preflight" in CODE
        block = CODE.split("if ($Preflight) {", 1)[1].split("# ----", 1)[0]
        assert "Join-Path $DataDir 'reports'" in block and "exit 0" in block
        assert CODE.index("Get-RunningMt5 $DataDir") < CODE.index("if ($Preflight) {")

    def test_braces_and_parentheses_balance(self) -> None:
        stripped = re.sub(r"'[^'\n]*'|\"[^\"\n]*\"", "''", CODE)
        for open_, close in ("{}", "()", "[]"):
            assert stripped.count(open_) == stripped.count(close), open_ + close


# ---------------------------------------------------------------------------- host command
def test_the_host_command_builds_checks_and_seals(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "spec.json").write_text(json.dumps(SPEC))
    (tmp_path / "TechiScalpResearchEA.ex5").write_bytes(EX5)
    (tmp_path / "news.json").write_bytes(NEWS)
    allow = ["--allow-ex5", evidence.sha256(EX5)]
    out = tmp_path / "package.zip"
    assert wp.main(["build", "--spec", str(tmp_path / "spec.json"), "--ex5", str(tmp_path / "TechiScalpResearchEA.ex5"),
                    "--data-file", str(tmp_path / "news.json"), "--out", str(out), *allow]) == 0  # fmt: skip
    assert wp.main(["check", str(out), *allow]) == 0
    assert '"check": "PASS"' in capsys.readouterr().out
    coll = tmp_path / "evidence.zip"
    issued = json.loads(unzip(out.read_bytes())[wp.PACKAGE_MANIFEST])[
        "nonce"
    ]  # random nonce at build
    coll.write_bytes(collection(out.read_bytes(), meta={"nonce": issued}))
    assert (
        wp.main(["seal", str(coll), "--package", str(out), "--out-dir", str(tmp_path), *allow]) == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert Path(report["bundle"]).name == f"{report['evidence_id']}.zip"
    assert wp.main(["check", str(out), "--allow-ex5", "0" * 64]) == 3
    assert '"refused": "unknown_ex5"' in capsys.readouterr().err

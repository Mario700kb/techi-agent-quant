"""IRE-4: the manual Windows research package ``techi-windows-test-package/1`` and its evidence (A3).

Three steps, the first and last in AQ, the middle one by hand on Windows:

1. ``build_package``: a ZIP the operator runs by hand in the MT5 Strategy Tester. It contains the allow-listed EX5,
   a tester ``.ini`` and ``.set`` GENERATED from a closed ``PackageSpec`` (local agents only, no cloud, no remote
   agents, no live trading, no DLL, no optimization, no forward period, no ``[Common]`` section, no login or password),
   optional data files for the EA (``MQL5\\Files``), the PowerShell 5.1 collector, ``README.txt``, a one-time nonce,
   ``package_manifest.json`` (SHA-256 of every file) and ``SHA256SUMS``. ``check_package`` re-derives every generated
   file from the manifest's spec and refuses any difference.
2. The operator runs the test, then ``Collect-TechiEvidence.ps1``. It verifies the package and copies the native
   evidence byte for byte into ``techi-windows-evidence-collection/1``: ``collection.json`` says what was captured and
   what is MISSING (never invented), with SHA-256 of everything.
3. ``seal_collection`` checks the collection against the issued package and seals a ``techi-research-evidence/1``
   bundle of source ``mt5_native_tester`` (IRE-5, unchanged): required evidence missing -> refused with the list.

Hold-out (2026-08-10T00:00Z, OD-06 A): the tester ``ToDate`` is a server-time date, exclusive (IRE-7, 2026-12-01;
the margin is kept) and server offsets lie between -12 h and +14 h, so the package needs ``ToDate + 1 day + 12 h <=
boundary`` (``ToDate <= 2026-08-08``). The seal refuses any run time (EA warm-up and first / last tick), deal or trade
on or after the boundary. Native evidence is never equivalent to Docker evidence (IRE-5 ``eligibility``).

Package revisions (``PackageSpec.revision``): an issued package stays verifiable, so every generated file is frozen
per revision and the collector is pinned by its sha256 (``RELEASED_COLLECTORS``). Revision 1 is the IRE-4 layout
(package ``ire7-s01-todate-001``); it is still checked and sealed, never built again. Revision 2 (after the first
native IRE-7 run, where the report folder did not exist and a log was locked while MT5 ran) adds
``ShutdownTerminal=1``, a collector ``-Preflight`` that refuses a missing ``<data>\reports`` folder before the test,
a collector that refuses to collect while MT5 runs and reads every file with shared access, and README steps for both.

Nothing here runs Windows, MT5 or a command; the package holds no credential, no account and no remote agent.
"""

from __future__ import annotations

import csv
import io
import json
import re
import secrets
import sys
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from maq_api.research import evidence
from maq_api.research.evidence import EvidenceError, canonical, sha256
from maq_api.research.jobs import PROTECTED_FROM

PACKAGE_FORMAT: Final = "techi-windows-test-package/1"
COLLECTION_FORMAT: Final = "techi-windows-evidence-collection/1"
COLLECTOR: Final = "Collect-TechiEvidence.ps1"
COLLECTOR_PATH: Final = Path(__file__).with_name("windows") / COLLECTOR
CURRENT_REVISION: Final = 2
RELEASED_COLLECTORS: Final = {  # package revision -> collector sha256; a collector change needs a new revision
    1: "abca50dd11ce7498e0ef04de548e94a57759222db87312403c6288a193e5f0ac",  # IRE-4, f181397
    2: "4070c51cda2367c786e2222a7cbb9c040e6f40818f6444ee485027a578670c6b",
}
PACKAGE_MANIFEST: Final = "package_manifest.json"
SUMS: Final = "SHA256SUMS"
SERVER_OFFSET_MARGIN: Final = timedelta(hours=12)
LATEST_TO_DATE: Final = (
    PROTECTED_FROM - timedelta(days=1) - SERVER_OFFSET_MARGIN
).date()  # 2026-08-08
MODELS: Final = {0: "every_tick", 1: "1_minute_ohlc", 2: "open_prices", 4: "every_tick_real"}
REQUIRED_ITEMS: Final = ("run.json", "deals.csv", "ea_trades.csv", "report.htm", "journal.log", "tester.ini",
                         PACKAGE_MANIFEST)  # fmt: skip
OPTIONAL_ITEMS: Final = (
    "decisions.csv",
    "equity.csv",
    "equity_samples.csv",
    "tester.log",
    "expert.set",
)
RUN_TIMES: Final = (
    "first_m1_bar_utc",
    "first_tick_utc",
    "last_tick_utc",
)  # warm-up start and the tick range
EXPECTED_EVIDENCE: Final = (
    REQUIRED_ITEMS + OPTIONAL_ITEMS + ("terminal_build", "history", "expert_match")
)
SECRET_WORD = re.compile(r"(?i)(pass|login|secret|token|hmac|key|credential|account|server)")
_NAME = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
_INI_SECTIONS: Final = ("[Tester]", "[Experts]")


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DataFile(_Closed):
    install_as: str = Field(
        pattern=r"^techi_research\\[A-Za-z0-9_-]{1,48}\.(json|csv|txt)$"
    )  # under MQL5\Files
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


#: H1-D1 G8: the EA warm-up starts days before ``FromDate`` (IRE-7: FromDate 2026-05-11 -> first M1 bar
#: 2026-05-08); the tester window is checked from this margin before ``FromDate`` (the seal checks the actual
#: ``first_m1_bar_utc`` again)
WARMUP_MARGIN: Final = timedelta(days=7)


def tester_span_problem(from_date: date, to_date: date) -> str | None:
    """H1-D1 G8 (operator direction 2026-12-08): why a tester window (server dates, ``to_date`` exclusive) may not
    run, or None. Its UTC extent, widened by the EA warm-up margin (7 days before ``from_date``) and the
    server-offset range (-14 h .. +12 h), must lie in development spans of the register: never validation (V),
    hold-out (H) or unclassified (U) data. For the factory IS this means ``from_date >= 2024-01-09``."""
    from maq_api.research import spans

    start = datetime(from_date.year, from_date.month, from_date.day, tzinfo=UTC)
    lo = start - WARMUP_MARGIN - timedelta(hours=14)
    hi = datetime(to_date.year, to_date.month, to_date.day, tzinfo=UTC) + timedelta(hours=12)
    try:
        spans.assert_job_window(lo, hi, purpose="development")
    except spans.SpanRefused as error:
        from maq_api.research import validation_exposure

        # G14: name the warm-up when only the EA warm-up margin reaches validation or embargo data
        found = validation_exposure.read_range_problem(
            lo, hi, window_start=start - timedelta(hours=14)
        )
        code = (
            f"{found[0]}: " if found is not None and found[0] == "warmup_in_validation_span" else ""
        )
        return (
            f"{code}the tester window {from_date} .. {to_date} (warm-up from {lo.isoformat()}) is refused by the "
            f"span register: {error}"
        )
    return None


class PackageSpec(_Closed):
    """Everything a package may vary: closed, typed, no path or command the operator would run."""

    package_id: str = Field(pattern=_NAME)
    expert_path: str = Field(
        pattern=r"^[A-Za-z0-9_]{1,32}\\[A-Za-z0-9_]{1,64}\.ex5$"
    )  # under MQL5\Experts
    symbol: str = Field(pattern=r"^[A-Z0-9._]{3,16}$")
    period: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1"]
    model: Literal[0, 1, 2, 4]
    from_date: date
    to_date: date
    deposit: float = Field(ge=100, le=10_000_000)
    execution_delay_ms: int = Field(
        default=0, ge=0, le=10_000
    )  # tester ExecutionMode: 0 = no delay
    currency: Literal["USD", "EUR"]
    leverage: int = Field(ge=1, le=500)
    inputs: dict[str, bool | int | float | str] = Field(max_length=64)
    data_files: dict[str, DataFile] = Field(default_factory=dict, max_length=8)
    strategy_version: str = Field(pattern=r"^[0-9a-f]{64}$")
    cost_model_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    job_spec_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    data_authorization: Literal["synthetic", "authorized_dev"]
    data_reference: str = Field(pattern=r"^[A-Za-z0-9 ._:/#-]{3,128}$")
    revision: Literal[1, 2] = (
        1  # absent in revision 1 manifests; build_package makes CURRENT_REVISION only
    )

    @field_validator("inputs")
    @classmethod
    def _inputs(cls, value: dict[str, Any]) -> dict[str, Any]:
        for name, item in value.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name) or SECRET_WORD.search(name):
                raise ValueError(f"input name {name!r} is not allowed")
            if isinstance(item, float) and item != item:
                raise ValueError(f"input {name} is NaN")
            if isinstance(item, str) and not re.fullmatch(r"[A-Za-z0-9 ._:/+-]{0,128}", item):
                raise ValueError(f"input {name} holds characters a preset cannot carry")
        return value

    @field_validator("data_files")
    @classmethod
    def _data_files(cls, value: dict[str, DataFile]) -> dict[str, DataFile]:
        for name in value:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}\.(json|csv|txt)", name) or SECRET_WORD.search(
                name
            ):
                raise ValueError(f"data file {name!r} is not allowed")
        return value

    @model_validator(mode="after")
    def _window(self) -> PackageSpec:
        if self.from_date >= self.to_date:
            raise ValueError("from_date must be before to_date")
        if self.to_date > LATEST_TO_DATE:
            raise ValueError(
                f"to_date reaches the protected window (latest allowed {LATEST_TO_DATE})"
            )
        problem = tester_span_problem(self.from_date, self.to_date)
        if problem:
            raise ValueError(problem)
        return self

    @property
    def set_name(self) -> str:
        return f"techi_{self.package_id}.set"

    @property
    def ex5_name(self) -> str:
        return self.expert_path.split("\\")[-1]


class PackageError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


# ---------------------------------------------------------------------------- generated files
def tester_ini(spec: PackageSpec) -> bytes:
    """The tester configuration (ASCII, CRLF). No [Common] section: the terminal never receives a login."""
    lines = [
        "; TECHI research package "
        + spec.package_id
        + " (techi-windows-test-package/1); generated, do not edit",
        "[Tester]",
        "Expert=" + spec.expert_path,
        "ExpertParameters=" + spec.set_name,
        "Symbol=" + spec.symbol,
        "Period=" + spec.period,
        f"Model={spec.model}",
        f"ExecutionMode={spec.execution_delay_ms}",
        "Optimization=0",
        "FromDate=" + spec.from_date.strftime("%Y.%m.%d"),
        "ToDate=" + spec.to_date.strftime("%Y.%m.%d"),
        "ForwardMode=0",
        "Deposit=" + (f"{spec.deposit:.2f}".rstrip("0").rstrip(".")),
        "Currency=" + spec.currency,
        f"Leverage=1:{spec.leverage}",
        "UseLocal=1",
        "UseRemote=0",
        "UseCloud=0",
        "Visual=0",
        "Report=reports\\techi_" + spec.package_id,
        "ReplaceReport=1",
        "ShutdownTerminal=" + ("1" if spec.revision >= 2 else "0"),
        "[Experts]",
        "AllowLiveTrading=0",
        "AllowDllImport=0",
        "Enabled=1",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def _value(item: bool | int | float | str) -> str:
    if isinstance(item, bool):
        return "true" if item else "false"
    return repr(item) if isinstance(item, float) else str(item)


def preset(spec: PackageSpec) -> bytes:
    """The EA inputs as MT5 saves a preset: UTF-16LE with a BOM and CRLF; plain values, never optimization ranges."""
    lines = [f"; TECHI research package {spec.package_id}; generated, do not edit"]
    lines += [f"{name}={_value(item)}" for name, item in sorted(spec.inputs.items())]
    return b"\xff\xfe" + ("\r\n".join(lines) + "\r\n").encode("utf-16-le")


def collector() -> bytes:
    return COLLECTOR_PATH.read_bytes()


def readme(spec: PackageSpec, ex5_sha256: str) -> bytes:
    if spec.revision >= 2:
        return _readme_r2(spec, ex5_sha256)
    lines = [
        f"TECHI research package {spec.package_id} ({PACKAGE_FORMAT})",
        "",
        "Manual native MT5 Strategy Tester run. Research only: no order reaches any account.",
        "Full instructions: docs/architecture/WINDOWS_TEST_PACKAGE.md in the TECHI Agent Quant repository.",
        "",
        "1. Verify the package (refuses on any changed file):",
        "   powershell -NoProfile -ExecutionPolicy Bypass -File .\\Collect-TechiEvidence.ps1 -PackageDir . -VerifyOnly",
        "2. Use a separate portable MT5 copy, logged in to a DEMO account with the INVESTOR (read-only) password.",
        "   Never run it next to a DEMO execution run on the same machine (M-17).",
        "3. Copy the files to the terminal data folder (File > Open Data Folder):",
        f"   expert/{spec.ex5_name}  ->  MQL5\\Experts\\{spec.expert_path}   (SHA-256 {ex5_sha256})",
        f"   {spec.set_name}  ->  MQL5\\Profiles\\Tester\\{spec.set_name}",
    ]
    lines += [
        f"   files/{name}  ->  MQL5\\Files\\{item.install_as}"
        for name, item in sorted(spec.data_files.items())
    ]
    lines += [
        "4. Close the terminal, then start the test from this folder:",
        '   terminal64.exe /portable /config:"<package folder>\\tester.ini"',
        "   Do not change any tester setting. Do not enable optimization, cloud or remote agents.",
        "5. When the test has finished, run the collector:",
        "   powershell -NoProfile -ExecutionPolicy Bypass -File .\\Collect-TechiEvidence.ps1 -PackageDir . "
        '-DataDir "<data folder>" -OutDir "<output folder>"',
        f"6. Upload techi-evidence-{spec.package_id}.zip to AQ. Missing items are listed in it; never add files by hand.",
        "",
        f"Tester window: {spec.from_date} .. {spec.to_date} (protected data from {PROTECTED_FROM:%Y-%m-%d} is refused).",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def _readme_r2(spec: PackageSpec, ex5_sha256: str) -> bytes:
    run = "powershell -NoProfile -ExecutionPolicy Bypass -File .\\Collect-TechiEvidence.ps1 -PackageDir ."
    lines = [
        f"TECHI research package {spec.package_id} ({PACKAGE_FORMAT}, revision {spec.revision})",
        "",
        "Manual native MT5 Strategy Tester run. Research only: no order reaches any account.",
        "Full instructions: docs/architecture/WINDOWS_TEST_PACKAGE.md in the TECHI Agent Quant repository.",
        "",
        "1. Verify the package (refuses on any changed file):",
        f"   {run} -VerifyOnly",
        "2. Use a separate portable MT5 copy, logged in to a DEMO account with the INVESTOR (read-only) password.",
        "   Never run it next to a DEMO execution run on the same machine (M-17). Then close MT5.",
        "3. In the terminal data folder (File > Open Data Folder; with /portable the terminal folder):",
        "   create the folder 'reports' (the tester does not create it and then writes no report), and copy:",
        f"   expert/{spec.ex5_name}  ->  MQL5\\Experts\\{spec.expert_path}   (SHA-256 {ex5_sha256})",
        f"   {spec.set_name}  ->  MQL5\\Profiles\\Tester\\{spec.set_name}",
    ]
    lines += [
        f"   files/{name}  ->  MQL5\\Files\\{item.install_as}"
        for name, item in sorted(spec.data_files.items())
    ]
    lines += [
        "4. Preflight, with MT5 closed (refuses a missing report folder, an old report, a wrong install):",
        f'   {run} -DataDir "<data folder>" -Preflight',
        "5. Start the test from this folder; MT5 closes by itself when the test ends (ShutdownTerminal=1):",
        '   terminal64.exe /portable /config:"<package folder>\\tester.ini"',
        "   Do not change any tester setting. Do not enable optimization, cloud or remote agents.",
        f"   The report is written to <data folder>\\reports\\techi_{spec.package_id}.htm",
        "6. When MT5 has closed, run the collector (it refuses while MT5 or a tester agent runs):",
        f'   {run} -DataDir "<data folder>" -OutDir "<output folder>"',
        f"7. Upload techi-evidence-{spec.package_id}.zip to AQ. Missing items are listed in it; never add files by hand.",
        "",
        f"Tester window: {spec.from_date} .. {spec.to_date} (protected data from {PROTECTED_FROM:%Y-%m-%d} is refused).",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def _sums(files: Mapping[str, bytes]) -> bytes:
    return "".join(f"{sha256(files[name])}  {name}\n" for name in sorted(files)).encode()


def _generated(spec: PackageSpec, ex5: bytes, data_files: Mapping[str, bytes],
               collector_bytes: bytes | None = None) -> dict[str, bytes]:  # fmt: skip
    files = {
        "tester.ini": tester_ini(spec),
        spec.set_name: preset(spec),
        f"expert/{spec.ex5_name}": ex5,
        COLLECTOR: collector() if collector_bytes is None else collector_bytes,
        "README.txt": readme(spec, sha256(ex5)),
    }
    files.update({f"files/{name}": data_files[name] for name in spec.data_files})
    return files


def _install_paths(spec: PackageSpec) -> dict[str, str]:
    paths = {f"expert/{spec.ex5_name}": "MQL5\\Experts\\" + spec.expert_path,
             spec.set_name: "MQL5\\Profiles\\Tester\\" + spec.set_name}  # fmt: skip
    paths.update(
        {
            f"files/{name}": "MQL5\\Files\\" + item.install_as
            for name, item in spec.data_files.items()
        }
    )
    return paths


CHECKLIST: Final = (
    "verify the package with the collector (-VerifyOnly)",
    "portable MT5 copy; DEMO account, investor (read-only) password; no DEMO execution run on the same machine",
    "install the EX5, the preset and the data files exactly as listed",
    "start the tester only with this tester.ini; change no setting; no optimization, cloud or remote agents",
    "run the collector after the test; upload the evidence ZIP unchanged",
)


def build_package(spec: PackageSpec, ex5: bytes, *, ex5_allowlist: frozenset[str],
                  data_files: Mapping[str, bytes] | None = None, nonce: str | None = None,
                  created_at: datetime | None = None) -> bytes:  # fmt: skip
    """A deterministic package ZIP for the spec (given the nonce and time). The EX5 must be allow-listed."""
    data_files = dict(data_files or {})
    if spec.revision != CURRENT_REVISION:
        raise PackageError(
            "old_revision",
            f"revision {spec.revision} is checked only; new packages are revision {CURRENT_REVISION}",
        )
    if sha256(collector()) != RELEASED_COLLECTORS[CURRENT_REVISION]:
        raise PackageError(
            "collector_changed", "the collector differs from the released one; add a revision"
        )
    if sha256(ex5) not in ex5_allowlist:
        raise PackageError(
            "unknown_ex5", "the EX5 is not in the allow-list (compile of record, IRE-3)"
        )
    if set(data_files) != set(spec.data_files):
        raise PackageError("data_files", "the data files differ from the spec")
    for name, content in data_files.items():
        if sha256(content) != spec.data_files[name].sha256:
            raise PackageError("data_files", f"{name} differs from the sha256 in the spec")
        _scan(name, content)
    files = _generated(spec, ex5, data_files)
    installs = _install_paths(spec)
    nonce = nonce or secrets.token_urlsafe(24)
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", nonce):
        raise PackageError("invalid_nonce")
    manifest = {
        "format": PACKAGE_FORMAT,
        "package_id": spec.package_id,
        "nonce": nonce,
        "created_at": (created_at or datetime.now(UTC)).astimezone(UTC).isoformat(),
        "holdout_boundary": PROTECTED_FROM.isoformat(),
        "spec": spec.model_dump(mode="json"),
        "ex5_sha256": sha256(ex5),
        "files": {
            name: {"sha256": sha256(data), "bytes": len(data), "install_as": installs.get(name)}
            for name, data in sorted(files.items())
        },
        "expected_evidence": list(EXPECTED_EVIDENCE),
        "checklist": list(CHECKLIST),
    }
    files[PACKAGE_MANIFEST] = json.dumps(manifest, indent=1, sort_keys=True).encode() + b"\n"
    files[SUMS] = _sums(files)
    package = evidence._zip(files)
    check_package(package, ex5_allowlist=ex5_allowlist)
    return package


def _scan(name: str, content: bytes) -> None:
    if evidence.FORBIDDEN_NAME.search(name):
        raise PackageError("forbidden_file", name)
    text = _text(content)
    for marker in evidence.FORBIDDEN_CONTENT:
        if marker in content or marker.decode() in text:
            raise PackageError("forbidden_content", f"{name} holds a credential marker")


def _text(content: bytes) -> str:
    if content.startswith(b"\xff\xfe"):
        return content[2:].decode("utf-16-le", errors="replace")
    return content.decode("utf-8", errors="replace")


def _read(data: bytes, kind: type[Exception] = PackageError) -> dict[str, bytes]:
    try:
        return evidence._read_zip(data)
    except EvidenceError as error:
        raise kind(error.code, str(error)) from error


def check_package(data: bytes, *, ex5_allowlist: frozenset[str]) -> dict[str, Any]:
    """Refuse a package that is not exactly what ``build_package`` makes for its own manifest; return the manifest."""
    files = _read(data)
    if PACKAGE_MANIFEST not in files or SUMS not in files:
        raise PackageError("no_manifest")
    try:
        manifest = evidence._strict_json(files[PACKAGE_MANIFEST], PACKAGE_MANIFEST)
    except EvidenceError as error:
        raise PackageError(error.code) from error
    if not isinstance(manifest, dict) or manifest.get("format") != PACKAGE_FORMAT:
        raise PackageError("invalid_manifest", "not a techi-windows-test-package/1 manifest")
    try:
        spec = PackageSpec.model_validate(manifest.get("spec"))
    except ValidationError as error:
        raise PackageError("invalid_spec", str(error.errors()[0].get("msg"))) from error
    if (
        manifest.get("package_id") != spec.package_id
        or manifest.get("holdout_boundary") != PROTECTED_FROM.isoformat()
    ):
        raise PackageError("invalid_manifest", "package id or hold-out boundary differs")
    ex5_name = f"expert/{spec.ex5_name}"
    if ex5_name not in files or sha256(files[ex5_name]) != manifest.get("ex5_sha256"):
        raise PackageError("tampered", "the EX5 does not match the manifest")
    if manifest["ex5_sha256"] not in ex5_allowlist:
        raise PackageError("unknown_ex5", "the EX5 is not in the allow-list")
    data_files = {name: files.get(f"files/{name}", b"") for name in spec.data_files}
    for name, content in data_files.items():
        if sha256(content) != spec.data_files[name].sha256:
            raise PackageError("tampered", f"files/{name} differs from the sha256 in the spec")
    packaged_collector = files.get(COLLECTOR, b"")
    if sha256(packaged_collector) != RELEASED_COLLECTORS[spec.revision]:
        raise PackageError(
            "tampered", f"{COLLECTOR} is not the released revision {spec.revision} collector"
        )
    expected = _generated(spec, files[ex5_name], data_files, packaged_collector)
    listed = manifest.get("files") or {}
    if set(files) != set(expected) | {PACKAGE_MANIFEST, SUMS} or set(listed) != set(expected):
        raise PackageError("unexpected_files", "the entries differ from what the spec generates")
    installs = _install_paths(spec)
    for name, content in expected.items():
        if files[name] != content:
            raise PackageError("tampered", f"{name} differs from the file generated from the spec")
        entry = listed[name]
        if entry != {
            "sha256": sha256(content),
            "bytes": len(content),
            "install_as": installs.get(name),
        }:
            raise PackageError("tampered", f"the manifest entry of {name} does not match")
        if name != ex5_name:
            _scan(name, content)
    if files[SUMS] != _sums({k: v for k, v in files.items() if k != SUMS}):
        raise PackageError("tampered", "SHA256SUMS does not match")
    nonce = manifest.get("nonce")
    if not isinstance(nonce, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", nonce):
        raise PackageError("invalid_nonce")
    _check_ini(files["tester.ini"])
    return manifest


def _check_ini(ini: bytes) -> None:
    """Defence in depth on the generated configuration (it is also compared byte for byte)."""
    text = ini.decode("ascii")
    sections = [line.strip() for line in text.splitlines() if line.strip().startswith("[")]
    if tuple(sections) != _INI_SECTIONS:
        raise PackageError(
            "invalid_ini", "only [Tester] and [Experts] are allowed (never [Common])"
        )
    values = dict(
        line.split("=", 1) for line in text.splitlines() if "=" in line and not line.startswith(";")
    )
    required = {"UseLocal": "1", "UseRemote": "0", "UseCloud": "0", "Optimization": "0", "ForwardMode": "0",
                "AllowLiveTrading": "0", "AllowDllImport": "0"}  # fmt: skip
    if any(values.get(key) != value for key, value in required.items()):
        raise PackageError(
            "invalid_ini", "local agents only; no cloud, optimization, forward, live or DLL"
        )
    if any(SECRET_WORD.search(key) for key in values if key not in ("ExpertParameters",)):
        raise PackageError("invalid_ini", "no login, password or server key")
    to_date = datetime.strptime(values["ToDate"], "%Y.%m.%d").date()
    if to_date > LATEST_TO_DATE:
        raise PackageError("holdout_refused", "ToDate reaches the protected window")


# ---------------------------------------------------------------------------- seal the collection
def _ea_trades(data: bytes) -> list[dict[str, Any]]:
    """The research EA's trades.csv mapped to the common trade schema; a field the EA does not report stays empty."""
    reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
    need = {"trade", "dir", "entry_utc", "entry_price", "volume", "sl", "tp", "exit_utc", "exit_price",
            "exit_reason", "native_profit", "native_commission", "native_swap", "native_net"}  # fmt: skip
    if not need <= set(reader.fieldnames or ()):
        raise EvidenceError("invalid_trades", "ea_trades.csv lacks the research EA columns")
    return [
        {"trade_id": r["trade"], "side": r["dir"], "entry_time": r["entry_utc"], "entry_price": r["entry_price"],
         "exit_time": r["exit_utc"], "exit_price": r["exit_price"], "volume": r["volume"], "stop": r["sl"],
         "target": r["tp"], "entry_reason": None, "exit_reason": r["exit_reason"], "gross": r["native_profit"],
         "commission": r["native_commission"], "swap": r["native_swap"], "spread_cost": None,
         "slippage_cost": None, "net": r["native_net"], "mfe": None, "mae": None}
        for r in reader
    ]  # fmt: skip


def _find(obj: Any, key: str) -> list[Any]:
    found: list[Any] = []
    if isinstance(obj, dict):
        for name, value in obj.items():
            if name == key:
                found.append(value)
            found += _find(value, key)
    elif isinstance(obj, list):
        for value in obj:
            found += _find(value, key)
    return found


def _holdout(files: Mapping[str, bytes], run: Any, trades: list[dict[str, Any]]) -> None:
    if True in _find(run, "holdout_boundary_reached"):
        raise EvidenceError("holdout_refused", "run.json: the EA reached its hold-out boundary")
    times = {key: _find(run, key) for key in RUN_TIMES}
    if not times["last_tick_utc"]:
        raise EvidenceError(
            "missing_evidence", "run.json has no last_tick_utc: the run window is unproven"
        )
    for key, values in times.items():
        for value in values:
            if value and evidence._time(str(value)) >= PROTECTED_FROM:
                raise EvidenceError("holdout_refused", f"run.json {key} is in the protected window")
    for row in csv.DictReader(io.StringIO(files["deals.csv"].decode("utf-8"))):
        if row.get("time_utc") and evidence._time(row["time_utc"]) >= PROTECTED_FROM:
            raise EvidenceError(
                "holdout_refused", f"deal {row.get('ticket')} is in the protected window"
            )
    for trade in trades:
        for column in ("entry_time", "exit_time"):
            if trade[column] and evidence._time(str(trade[column])) >= PROTECTED_FROM:
                raise EvidenceError(
                    "holdout_refused", f"trade {trade['trade_id']} is in the protected window"
                )
    _span_times(times, trades)


def _span_times(times: Mapping[str, list[Any]], trades: list[dict[str, Any]]) -> None:
    """H1-D1 G8: the run (EA warm-up start and the tick range) and every trade lie in development spans: a warm-up
    or a trade in validation (V) or unclassified (U) time refuses the evidence (the hold-out is checked above)."""
    from maq_api.research import spans

    stamps = [
        (f"run.json {key}", value) for key, values in times.items() for value in values if value
    ]
    stamps += [
        (f"trade {t['trade_id']} {c}", t[c])
        for t in trades
        for c in ("entry_time", "exit_time")
        if t[c]
    ]
    for where, value in stamps:
        cls = spans.class_at(evidence._time(str(value)))
        if cls in ("V", "U"):
            raise EvidenceError(
                f"{cls.lower()}_span_refused", f"{where} is {spans.LABELS[cls]} data"
            )


_SUM_LINE = re.compile(r"([0-9a-f]{64})  ([A-Za-z0-9._-]{1,128})")


def _check_collection_sums(files: Mapping[str, bytes]) -> None:
    """The collector's SHA256SUMS: one ``<sha256>  <name>\\n`` line per other entry, each exactly once, in the order
    the collector wrote them (PowerShell keeps its own order; the seal never assumed a sorted file before IRE-7
    attempt 002 showed it). Every hash must match; a missing, extra, duplicate or malformed line is tampering."""
    try:
        text = files[SUMS].decode("ascii")
    except UnicodeDecodeError as error:
        raise EvidenceError("tampered", "SHA256SUMS is not ASCII") from error
    if not text.endswith("\n") or "\r" in text:
        raise EvidenceError("tampered", "SHA256SUMS lines must end in LF")
    listed: dict[str, str] = {}
    for line in text[:-1].split("\n"):
        match = _SUM_LINE.fullmatch(line)
        if match is None or match[2] in listed:
            raise EvidenceError("tampered", f"SHA256SUMS line {line[:80]!r}")
        listed[match[2]] = match[1]
    entries = {name: data for name, data in files.items() if name != SUMS}
    if set(listed) != set(entries):
        raise EvidenceError("tampered", "SHA256SUMS does not list exactly the collection entries")
    for name, digest in listed.items():
        if sha256(entries[name]) != digest:
            raise EvidenceError("tampered", f"SHA256SUMS does not match {name}")


def seal_collection(collection_zip: bytes, package_zip: bytes, *, ex5_allowlist: frozenset[str],
                    generated_at: datetime | None = None) -> tuple[bytes, dict[str, Any]]:  # fmt: skip
    """Check the collector's ZIP against the issued package and seal the ``mt5_native_tester`` evidence bundle.

    Returns the bundle and a report (what was carried, what optional evidence is missing, the limitations).
    Required evidence that is missing, refused or changed raises ``EvidenceError`` and nothing is sealed.
    """
    package = _read(package_zip)
    manifest = check_package(package_zip, ex5_allowlist=ex5_allowlist)
    spec = PackageSpec.model_validate(manifest["spec"])
    files = _read(collection_zip, EvidenceError)
    if "collection.json" not in files or SUMS not in files:
        raise EvidenceError("invalid_collection", "collection.json or SHA256SUMS is missing")
    _check_collection_sums(files)
    collection = evidence._strict_json(files["collection.json"], "collection.json")
    if not isinstance(collection, dict) or collection.get("format") != COLLECTION_FORMAT:
        raise EvidenceError("invalid_collection", "not a techi-windows-evidence-collection/1")
    if (
        collection.get("package_id") != spec.package_id
        or collection.get("nonce") != manifest["nonce"]
    ):
        raise EvidenceError("tampered", "the collection names another package or nonce")
    if collection.get("collector_sha256") != sha256(package[COLLECTOR]):
        raise EvidenceError("tampered", "the collection was not made by the package's collector")
    items = collection.get("items")
    if not isinstance(items, dict) or not all(isinstance(item, dict) for item in items.values()):
        raise EvidenceError("invalid_collection", "collection.json items")
    allowed = set(REQUIRED_ITEMS) | set(OPTIONAL_ITEMS)
    if set(items) - allowed or set(files) - allowed - {"collection.json", SUMS}:
        raise EvidenceError(
            "unexpected_files", "the collection holds items outside the evidence list"
        )
    for name, item in items.items():
        captured = item.get("status") == "captured"
        if captured != (name in files):
            raise EvidenceError("tampered", f"{name}: the collection and its entries disagree")
        if captured and (
            item.get("sha256") != sha256(files[name]) or item.get("bytes") != len(files[name])
        ):
            raise EvidenceError("tampered", f"{name} does not match collection.json")
        if name in files and name.endswith(".log"):
            _scan_log(name, files[name])
    # missing evidence is reported, never filled in
    missing = [name for name in REQUIRED_ITEMS if name not in files]
    terminal = collection.get("terminal") or {}
    build = terminal.get("build")
    if not isinstance(build, int) or isinstance(build, bool) or build < 1:
        missing.append("terminal_build")
    history = collection.get("history") or []
    if not isinstance(history, list) or not all(
        isinstance(h, dict) and {"path", "sha256", "bytes"} <= set(h) for h in history
    ):
        raise EvidenceError("invalid_collection", "collection.json history")
    if not history:
        missing.append("history")
    if (collection.get("expert") or {}).get("status") != "match" or (
        collection.get("expert") or {}
    ).get("sha256") != manifest["ex5_sha256"]:
        missing.append("expert_match")
    if missing:
        raise EvidenceError("missing_evidence", ", ".join(missing))
    # the package files that were used are the issued ones
    if (
        files["tester.ini"] != package["tester.ini"]
        or files[PACKAGE_MANIFEST] != package[PACKAGE_MANIFEST]
    ):
        raise EvidenceError(
            "tampered", "tester.ini or package_manifest.json differs from the issued package"
        )
    if "expert.set" in files and files["expert.set"] != package[spec.set_name]:
        raise EvidenceError("tampered", "expert.set differs from the issued package")
    preset_status = (collection.get("preset") or {}).get("status")
    journal_build = re.search(r"build (\d{3,5})", _text(files["journal.log"]))
    if journal_build and int(journal_build[1]) != build:
        raise EvidenceError("tampered", "the terminal build differs from the journal")
    run = evidence._strict_json(files["run.json"], "run.json")
    trades = _ea_trades(files["ea_trades.csv"])
    _holdout(files, run, trades)
    history_rows = sorted((h["path"], h["sha256"], h["bytes"]) for h in history)
    for path, digest, size in history_rows:
        if not re.fullmatch(
            r"bases/[A-Za-z0-9 ._-]+/(history|ticks)/[A-Z0-9._]+/[0-9]{4,6}\.(hcc|tkc)", str(path)
        ):
            raise EvidenceError("invalid_collection", f"unexpected history path {path}")
        if str(path).split("/")[3] != spec.symbol:
            raise EvidenceError("unauthorized_data", f"history of another symbol: {path}")
        if not re.fullmatch(r"[0-9a-f]{64}", str(digest)) or not isinstance(size, int):
            raise EvidenceError("invalid_collection", f"history entry {path}")
    window_end = datetime.combine(spec.to_date + timedelta(days=1), datetime.min.time(), UTC)
    bundle_files = {
        evidence.TRADES: evidence.trades_csv(trades),
        "run.json": files["run.json"],
        "deals.csv": files["deals.csv"],
        "report.htm": files["report.htm"],
        "journal.log": files["journal.log"],
        "tester.ini": files["tester.ini"],
        PACKAGE_MANIFEST: files[PACKAGE_MANIFEST],
    }
    identity = evidence.Identity(job_spec_sha256=spec.job_spec_sha256, package_id=spec.package_id,
                                 nonce=manifest["nonce"], strategy_version=spec.strategy_version,
                                 cost_model_sha256=spec.cost_model_sha256, config_sha256=sha256(files["tester.ini"]),
                                 generated_at=generated_at or datetime.now(UTC))  # fmt: skip
    engine = evidence.Engine(kind="mt5_strategy_tester", terminal_build=build, ex5_sha256=manifest["ex5_sha256"],
                             tester_model=MODELS[spec.model])  # fmt: skip
    dataset = evidence.Dataset(sha256=sha256(canonical(history_rows)), instrument=spec.symbol, timeframe=spec.period,
                               window_start=datetime.combine(spec.from_date, datetime.min.time(), UTC),
                               window_end=window_end, authorization=spec.data_authorization)  # fmt: skip
    bundle = evidence.build_bundle("mt5_native_tester", bundle_files, identity, engine, dataset)
    sealed = evidence.validate(
        bundle, issued_nonces=frozenset({manifest["nonce"]}), ex5_allowlist=ex5_allowlist
    )
    report = {
        "evidence_id": sealed.evidence_id,
        "duplicate_key": sealed.duplicate_key,
        "trades": sealed.metrics.trades,
        "terminal_build": build,
        "terminal_build_source": terminal.get("source"),
        "missing_optional": sorted(n for n in OPTIONAL_ITEMS if n not in files),
        "not_carried": sorted(n for n in files if n in OPTIONAL_ITEMS),
        "preset_installed": preset_status,
        "history_files": len(history_rows),
        "limitations": [
            "not_carried: techi-research-evidence/1 fixes the native file list; optional items stay in the "
            "collection ZIP, hashed in collection.json",
            "no_entry_reason / no_spread_slippage / no_mfe_mae: the research EA does not report them (empty)",
            "history: fingerprints of the terminal's files; a year or month file can extend past the window and "
            "is hashed, never parsed",
            "origin: dashboard reauth + one-time nonce; no signing key (IRE design section 7)",
        ],
    }
    return bundle, report


def _scan_log(name: str, content: bytes) -> None:
    text = _text(content)
    for marker in evidence.FORBIDDEN_CONTENT:
        if marker.decode() in text:
            raise EvidenceError("forbidden_content", f"{name} holds a credential marker")


# ---------------------------------------------------------------------------- host command
def main(argv: list[str] | None = None) -> int:
    """``python -m maq_api.research.windows_package build|check|seal`` (host only; no network, no database)."""
    import argparse

    parser = argparse.ArgumentParser(prog="windows_package")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument("--spec", required=True, type=Path)
    build.add_argument("--ex5", required=True, type=Path)
    build.add_argument("--allow-ex5", action="append", default=[])
    build.add_argument(
        "--allowlist",
        type=Path,
        help="techi-ex5-allowlist/1 file (roles research, research_executor)",
    )
    build.add_argument("--data-file", action="append", default=[], type=Path)
    build.add_argument("--out", required=True, type=Path)
    check = sub.add_parser("check")
    check.add_argument("package", type=Path)
    check.add_argument("--allow-ex5", action="append", default=[])
    check.add_argument(
        "--allowlist",
        type=Path,
        help="techi-ex5-allowlist/1 file (roles research, research_executor)",
    )
    seal = sub.add_parser("seal")
    seal.add_argument("collection", type=Path)
    seal.add_argument("--package", required=True, type=Path)
    seal.add_argument("--allow-ex5", action="append", default=[])
    seal.add_argument(
        "--allowlist",
        type=Path,
        help="techi-ex5-allowlist/1 file (roles research, research_executor)",
    )
    seal.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    allow = frozenset(args.allow_ex5)
    if args.allowlist is not None:
        from maq_api.research import ex5_allowlist

        allow |= ex5_allowlist.research_package_hashes(args.allowlist)
    try:
        if args.command == "build":
            spec = PackageSpec.model_validate(evidence._strict_json(args.spec.read_bytes(), "spec"))
            data = {path.name: path.read_bytes() for path in args.data_file}
            package = build_package(
                spec, args.ex5.read_bytes(), ex5_allowlist=allow, data_files=data
            )
            if args.out.exists():
                raise PackageError("exists", str(args.out))
            args.out.write_bytes(package)
            print(json.dumps({"package": str(args.out), "sha256": sha256(package)}))
        elif args.command == "check":
            manifest = check_package(args.package.read_bytes(), ex5_allowlist=allow)
            print(json.dumps({"check": "PASS", "package_id": manifest["package_id"]}))
        else:
            bundle, report = seal_collection(args.collection.read_bytes(), args.package.read_bytes(),
                                             ex5_allowlist=allow)  # fmt: skip
            target = args.out_dir / f"{report['evidence_id']}.zip"
            if target.exists():
                raise PackageError("exists", str(target))
            target.write_bytes(bundle)
            print(json.dumps({**report, "bundle": str(target)}, indent=1))
    except (PackageError, EvidenceError, ValidationError) as error:
        print(json.dumps({"refused": getattr(error, "code", "invalid_spec"), "detail": str(error)}),
              file=sys.stderr)  # fmt: skip
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

"""IRE-5: the research evidence bundle ``techi-research-evidence/1`` (A3; consumed by the future A4 importer).

A bundle is a ZIP with forward-slash entry names:

* ``evidence.json``: the manifest (closed schema below): who ran what, on which data, with which engine and
  configuration, the summary metrics, the eligibility and limitations, and the sha256 / size of every other entry;
* ``trades.csv``: one row per closed trade in the common trade schema (``TRADE_COLUMNS``);
* ``docker_engine`` bundles: ``job.json`` (``techi-research-job/1``) and ``result.json`` (``techi-research-result/1``,
  the research-engine runner's output, reused as is);
* ``mt5_native_tester`` bundles (manual Windows runs, IRE-4 collector): ``run.json``, ``deals.csv``, ``report.htm``,
  ``journal.log``, ``tester.ini`` and ``package_manifest.json``, kept byte for byte.

The two sources are never treated as equivalent: each declares its source, engine identity and limitations, and
eligibility is derived per source (a native tester run is a reference, not a Docker trial, and vice versa).

``evidence_id`` = sha256 of the canonical manifest without the id. Any change to any byte of any entry or of the
manifest is detected. ``duplicate_key`` (source + job or package + trade digest) lets the importer refuse the same
evidence twice, even repackaged. The protected boundary (2026-08-10T00:00Z, OD-06 A) bounds the dataset window, every
trade and the tester ``ToDate``. Validation never needs market data and never imports anything.

Implemented here: the contract, the Docker bundle builder and the validator with the §5.3 refusals. NOT here: the A4
importer (storage, ``research_evidence`` / ``research_runs`` tables, trial counting) and the IRE-4 collector.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import statistics
import zipfile
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from maq_api.research.jobs import PROTECTED_FROM

FORMAT: Final = "techi-research-evidence/1"
MANIFEST: Final = "evidence.json"
TRADES: Final = "trades.csv"
TRADE_COLUMNS: Final = (
    "trade_id", "side", "entry_time", "entry_price", "exit_time", "exit_price", "volume", "stop", "target",
    "entry_reason", "exit_reason", "gross", "commission", "swap", "spread_cost", "slippage_cost", "net", "mfe", "mae",
)  # fmt: skip
SOURCE_FILES: Final = {
    "docker_engine": frozenset({MANIFEST, TRADES, "job.json", "result.json"}),
    "mt5_native_tester": frozenset({MANIFEST, TRADES, "run.json", "deals.csv", "report.htm", "journal.log",
                                    "tester.ini", "package_manifest.json"}),
}  # fmt: skip
MAX_BUNDLE_BYTES: Final = 64 * 1024 * 1024
MAX_ENTRIES: Final = 32
MAX_RATIO: Final = 100  # uncompressed / compressed per entry (zip-bomb guard)
FORBIDDEN_NAME = re.compile(
    r"(?i)(^|/)(auth\.json|.*\.key|.*hmac.*|.*password.*|.*secret.*|.*credential.*)$"
)
FORBIDDEN_CONTENT: Final = (
    b"PRIVATE KEY",
    b"Password=",
    b"password=",
    b"techi_demo",
    b"auth_token",
)
SHA = Field(pattern=r"^[0-9a-f]{64}$")


class EvidenceError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FileEntry(_Closed):
    sha256: str = SHA
    bytes: int = Field(ge=0)


class Dataset(_Closed):
    sha256: str = SHA
    instrument: str = Field(pattern=r"^[A-Z0-9._]{3,16}$")
    timeframe: str = Field(pattern=r"^(M1|M5|M15|M30|H1|H4|D1)$")
    window_start: datetime
    window_end: datetime
    authorization: Literal["synthetic", "authorized_dev"]

    @field_validator("window_start", "window_end")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("timestamps carry a time zone")
        return value.astimezone(UTC)


class Engine(_Closed):
    kind: Literal["techi_research_engine", "mt5_strategy_tester"]
    image: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")  # docker
    engine_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")  # docker
    terminal_build: int | None = Field(default=None, ge=1)  # native
    ex5_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")  # native
    tester_model: str | None = Field(
        default=None, max_length=64
    )  # native: every tick / 1 minute OHLC / ...


class Identity(_Closed):
    job_spec_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    package_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._-]{1,64}$")
    nonce: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{16,128}$")
    strategy_version: str = SHA
    cost_model_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    config_sha256: str = SHA  # docker: result sha256; native: tester.ini sha256
    generated_at: datetime


class Metrics(_Closed):
    trades: int = Field(ge=0)
    wins: int = Field(ge=0)
    losses: int = Field(ge=0)
    gross: float
    net: float
    commission: float
    swap: float
    spread_cost: float | None
    slippage_cost: float | None
    gross_profit: float
    gross_loss: float
    profit_factor: float | None
    expectancy: float | None
    win_rate: float | None
    max_drawdown: float
    mfe_mean: float | None
    mae_mean: float | None
    exit_reasons: dict[str, int]
    entry_reasons: dict[str, int]


class Eligibility(_Closed):
    status: Literal["research_trial", "native_reference", "not_eligible"]
    reasons: list[str]
    limitations: list[str]
    equivalent_to: list[str] = Field(
        default_factory=list, max_length=0
    )  # sources are never declared equivalent


class Benchmark(_Closed):
    """G2 (OD-40): the research engine's seeded random-strategy benchmark, copied from result.json (re-checked)."""

    method: str
    #: SF2.2 / audit F01: the random-null financing rule (``techi-benchmark-financing/1``); absent = evidence written
    #: before v03.18.0 (its null paid no swap)
    financing: str | None = None
    seeds: int = Field(ge=1)
    seed_first: int
    seed_last: int
    window_bars: int = Field(ge=0)
    trades: int = Field(ge=0)
    p95: float
    median: float
    strategy_net: float
    g2_pass: bool
    nets_sha256: str = SHA


class Manifest(_Closed):
    format: Literal["techi-research-evidence/1"]
    evidence_id: str = SHA
    source: Literal["docker_engine", "mt5_native_tester"]
    identity: Identity
    engine: Engine
    dataset: Dataset
    holdout_boundary: datetime
    metrics: Metrics
    eligibility: Eligibility
    duplicate_key: str = SHA
    files: dict[str, FileEntry]
    benchmark: Benchmark | None = (
        None  # present only when the run recorded one (older bundles: absent)
    )


def manifest_schema() -> dict[str, Any]:
    """The JSON schema of the manifest, for the A4 importer (published under docs/schemas)."""
    return Manifest.model_json_schema()


# ---------------------------------------------------------------------------- helpers
def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(obj: Any) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def _strict_json(data: bytes, name: str) -> Any:
    def no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise EvidenceError("invalid_json", f"{name}: duplicate key")
        return dict(pairs)

    def no_constant(value: str) -> Any:
        raise EvidenceError("invalid_json", f"{name}: {value} is not JSON")

    try:
        return json.loads(
            data.decode("utf-8"), object_pairs_hook=no_duplicates, parse_constant=no_constant
        )
    except (UnicodeDecodeError, ValueError) as error:
        if isinstance(error, EvidenceError):
            raise
        raise EvidenceError("invalid_json", name) from error


def _time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def trades_csv(rows: Iterable[Mapping[str, Any]]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(
        out, fieldnames=TRADE_COLUMNS, lineterminator="\n", extrasaction="ignore"
    )
    writer.writeheader()
    for row in rows:
        writer.writerow({c: ("" if row.get(c) is None else row.get(c)) for c in TRADE_COLUMNS})
    return out.getvalue().encode()


def read_trades(data: bytes) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
    if tuple(reader.fieldnames or ()) != TRADE_COLUMNS:
        raise EvidenceError("invalid_trades", "trades.csv columns differ from the trade schema")
    return list(reader)


def _num(value: str) -> float | None:
    return None if value in ("", None) else float(value)


def compute_metrics(rows: list[dict[str, str]]) -> Metrics:
    nets = [_num(r["net"]) or 0.0 for r in rows]
    grosses = [_num(r["gross"]) or 0.0 for r in rows]
    profit = sum(n for n in nets if n > 0)
    loss = -sum(n for n in nets if n < 0)
    equity = peak = drawdown = 0.0
    for n in nets:
        equity += n
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)

    def total(column: str) -> float | None:
        values = [_num(r[column]) for r in rows]
        return (
            None
            if any(v is None for v in values)
            else round(sum(v for v in values if v is not None), 6)
        )

    def mean(column: str) -> float | None:
        values = [_num(r[column]) for r in rows]
        if not values or any(v is None for v in values):
            return None
        return round(statistics.fmean(v for v in values if v is not None), 6)

    def counts(column: str) -> dict[str, int]:
        found: dict[str, int] = {}
        for r in rows:
            found[r[column] or "unknown"] = found.get(r[column] or "unknown", 0) + 1
        return dict(sorted(found.items()))

    return Metrics(
        trades=len(rows), wins=sum(n > 0 for n in nets), losses=sum(n < 0 for n in nets),
        gross=round(sum(grosses), 6), net=round(sum(nets), 6), commission=total("commission") or 0.0,
        swap=total("swap") or 0.0, spread_cost=total("spread_cost"), slippage_cost=total("slippage_cost"),
        gross_profit=round(profit, 6), gross_loss=round(loss, 6),
        profit_factor=round(profit / loss, 6) if loss > 0 else None,
        expectancy=round(statistics.fmean(nets), 6) if nets else None,
        win_rate=round(sum(n > 0 for n in nets) / len(nets), 6) if nets else None,
        max_drawdown=round(drawdown, 6), mfe_mean=mean("mfe"), mae_mean=mean("mae"),
        exit_reasons=counts("exit_reason"), entry_reasons=counts("entry_reason"),
    )  # fmt: skip


def eligibility(source: str, dataset: Dataset, metrics: Metrics) -> Eligibility:
    reasons, limitations = [], []
    if source == "docker_engine":
        limitations += ["costs_in_fill_prices: spread and slippage are inside the fills, not itemized",
                        "no_mfe_mae: the engine does not record excursions"]  # fmt: skip
        status = "research_trial"
    else:
        limitations += ["native_tester: not equivalent to the Docker engine; a reference run",
                        "manual_transport: collected by the operator"]  # fmt: skip
        status = "native_reference"
    if dataset.authorization == "synthetic":
        limitations.append("synthetic_data: says nothing about any market")
    if metrics.trades == 0:
        reasons.append("no_trades")
        status = "not_eligible"
    reasons.append(
        "record_only: evidence is a record, never a permission (no promotion, PAPER or DEMO)"
    )
    return Eligibility(status=status, reasons=reasons, limitations=limitations)


def duplicate_key(source: str, identity: Identity, trades: bytes) -> str:
    anchor = (
        identity.job_spec_sha256
        if source == "docker_engine"
        else f"{identity.package_id}:{identity.nonce}"
    )
    return sha256(canonical({"source": source, "anchor": anchor, "trades": sha256(trades)}))


def _seal(body: dict[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in body.items() if k != "evidence_id"}
    return {**body, "evidence_id": sha256(canonical(body))}


def _zip(files: Mapping[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(
                name, date_time=(2026, 1, 1, 0, 0, 0)
            )  # fixed: the bytes depend on content only
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, files[name])
    return out.getvalue()


def build_bundle(source: str, files: Mapping[str, bytes], identity: Identity, engine: Engine,
                 dataset: Dataset, benchmark: Mapping[str, Any] | None = None) -> bytes:  # fmt: skip
    """Seal a bundle from its entries (``trades.csv`` included); the manifest is computed, never supplied."""
    if dataset.window_end > PROTECTED_FROM:
        raise EvidenceError("holdout_refused", "the dataset window reaches the protected boundary")
    rows = read_trades(files[TRADES])
    metrics = compute_metrics(rows)
    body = {
        "format": FORMAT, "source": source, "identity": identity.model_dump(mode="json"),
        "engine": engine.model_dump(mode="json"), "dataset": dataset.model_dump(mode="json"),
        "holdout_boundary": PROTECTED_FROM.isoformat(), "metrics": metrics.model_dump(mode="json"),
        "eligibility": eligibility(source, dataset, metrics).model_dump(mode="json"),
        "duplicate_key": duplicate_key(source, identity, files[TRADES]),
        "files": {name: {"sha256": sha256(data), "bytes": len(data)} for name, data in sorted(files.items())},
    }  # fmt: skip
    if benchmark is not None:
        bench: dict[str, Any] = Benchmark.model_validate(dict(benchmark)).model_dump(mode="json")
        if bench.get("financing") is None:  # evidence without it stays byte-identical
            bench.pop("financing", None)
        body["benchmark"] = bench
    manifest = _seal(body)
    Manifest.model_validate(manifest)
    return _zip({**files, MANIFEST: canonical(manifest)})


def build_docker_bundle(job: Mapping[str, Any], output: Mapping[str, Any], *, image: str,
                        instrument: str, timeframe: str, authorization: str,
                        generated_at: datetime | None = None) -> bytes:  # fmt: skip
    """A ``docker_engine`` bundle from a research job and the runner's output document (``result`` + sha)."""
    result = dict(output["result"])
    if sha256(canonical(result)) != output.get("result_sha256"):
        raise EvidenceError("result_mismatch", "result_sha256 does not recompute")
    trades = list(result.get("trade_list", []))
    if sha256(canonical(trades)) != result.get("trades_sha256"):
        raise EvidenceError("result_mismatch", "trades_sha256 does not recompute")
    files = {
        "job.json": canonical(dict(job)),
        "result.json": canonical(dict(output)),
        TRADES: trades_csv(trades),
    }
    identity = Identity(job_spec_sha256=result["job_sha256"], strategy_version=result["strategy_version"],
                        cost_model_sha256=result["cost_model"], config_sha256=output["result_sha256"],
                        generated_at=generated_at or datetime.now(UTC))  # fmt: skip
    engine = Engine(
        kind="techi_research_engine", image=image, engine_sha256=result["engine_sha256"]
    )
    dataset = Dataset(sha256=result["dataset"], instrument=instrument, timeframe=timeframe,
                      window_start=_time(result["window"]["start"]), window_end=_time(result["window"]["end"]),
                      authorization=authorization)  # fmt: skip
    return build_bundle("docker_engine", files, identity, engine, dataset, result.get("benchmark"))


# ---------------------------------------------------------------------------- validation
def _read_zip(data: bytes) -> dict[str, bytes]:
    if len(data) > MAX_BUNDLE_BYTES:
        raise EvidenceError("too_large")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise EvidenceError("not_a_zip") from error
    infos = archive.infolist()
    if len(infos) > MAX_ENTRIES:
        raise EvidenceError("too_many_entries")
    files: dict[str, bytes] = {}
    for info in infos:
        name = info.filename
        if "\\" in name:
            raise EvidenceError("backslash_entry", name)
        if name.startswith("/") or ".." in name.split("/") or name.endswith("/") or ":" in name:
            raise EvidenceError("unsafe_entry", name)
        if FORBIDDEN_NAME.search(name):
            raise EvidenceError("forbidden_file", name)
        if info.compress_size and info.file_size / info.compress_size > MAX_RATIO:
            raise EvidenceError("compression_ratio", name)
        if name in files:
            raise EvidenceError("duplicate_entry", name)
        content = archive.read(info)
        for marker in FORBIDDEN_CONTENT:
            if marker in content:
                raise EvidenceError("forbidden_content", f"{name} holds a credential marker")
        files[name] = content
    return files


def _ini_to_date(ini: bytes) -> datetime:
    match = re.search(rb"(?im)^\s*ToDate\s*=\s*(\d{4})\.(\d{2})\.(\d{2})\s*$", ini)
    if match is None:
        raise EvidenceError("invalid_ini", "tester.ini has no ToDate")
    return datetime(int(match[1]), int(match[2]), int(match[3]), tzinfo=UTC)


def validate(data: bytes, *, issued_nonces: frozenset[str] = frozenset(), used_nonces: frozenset[str] = frozenset(),
             ex5_allowlist: frozenset[str] = frozenset(), known_duplicates: frozenset[str] = frozenset()
             ) -> Manifest:  # fmt: skip
    """Every check the A4 importer needs before storing a bundle; raises ``EvidenceError`` with a stable code."""
    files = _read_zip(data)
    if MANIFEST not in files:
        raise EvidenceError("no_manifest")
    raw = _strict_json(files[MANIFEST], MANIFEST)
    try:
        manifest = Manifest.model_validate(raw)
    except ValidationError as error:
        raise EvidenceError("invalid_manifest", str(error.errors()[0].get("loc"))) from error
    if raw.get("evidence_id") != _seal(raw)["evidence_id"]:
        raise EvidenceError("tampered", "the manifest does not match its evidence_id")
    listed = set(manifest.files)
    if listed != set(files) - {MANIFEST} or (listed | {MANIFEST}) != SOURCE_FILES[manifest.source]:
        raise EvidenceError("unexpected_files", "the entries differ from the source's file list")
    for name, entry in manifest.files.items():
        if sha256(files[name]) != entry.sha256 or len(files[name]) != entry.bytes:
            raise EvidenceError("tampered", f"{name} does not match its sha256")
    # hold-out: the declared window, every trade and (native) the tester ToDate
    boundary = PROTECTED_FROM
    if manifest.holdout_boundary != boundary or manifest.dataset.window_end > boundary:
        raise EvidenceError("holdout_refused", "the dataset window reaches the protected boundary")
    rows = read_trades(files[TRADES])
    for row in rows:
        for column in ("entry_time", "exit_time"):
            if row[column] and _time(row[column]) >= boundary:
                raise EvidenceError(
                    "holdout_refused",
                    f"trade {row['trade_id']} {column} is in the protected window",
                )
    if compute_metrics(rows) != manifest.metrics:
        raise EvidenceError("metrics_mismatch", "the metrics do not recompute from trades.csv")
    if manifest.eligibility != eligibility(manifest.source, manifest.dataset, manifest.metrics):
        raise EvidenceError("eligibility_mismatch")
    if manifest.duplicate_key != duplicate_key(manifest.source, manifest.identity, files[TRADES]):
        raise EvidenceError("tampered", "duplicate_key does not recompute")
    if manifest.duplicate_key in known_duplicates:
        raise EvidenceError("duplicate", "this evidence was already imported")
    if manifest.source == "docker_engine":
        _validate_docker(manifest, files)
    else:
        if manifest.benchmark is not None:
            raise EvidenceError("tampered", "only a research engine run records a G2 benchmark")
        _validate_native(manifest, files, issued_nonces, used_nonces, ex5_allowlist)
    return manifest


def _validate_docker(manifest: Manifest, files: dict[str, bytes]) -> None:
    from maq_api.research import jobs

    if (
        manifest.engine.kind != "techi_research_engine"
        or not manifest.engine.image
        or not manifest.engine.engine_sha256
    ):
        raise EvidenceError(
            "invalid_engine", "a docker_engine bundle names the image digest and engine sha256"
        )
    job = jobs.parse_spec(
        _strict_json(files["job.json"], "job.json")
    )  # the job spec re-validated (hold-out too)
    output = _strict_json(files["result.json"], "result.json")
    result = output.get("result") or {}
    if sha256(canonical(result)) != output.get("result_sha256"):
        raise EvidenceError("tampered", "result.json does not match its result_sha256")
    if jobs.spec_sha256(job) != result.get(
        "job_sha256"
    ) or manifest.identity.job_spec_sha256 != result.get("job_sha256"):
        raise EvidenceError("tampered", "the job, the result and the manifest name different jobs")
    if result.get("trades_sha256") != sha256(canonical(result.get("trade_list", []))):
        raise EvidenceError("tampered", "the result's trade list does not match its trades_sha256")
    if trades_csv(result.get("trade_list", [])) != files[TRADES]:
        raise EvidenceError("tampered", "trades.csv is not the result's trade list")
    recorded = result.get("benchmark")
    declared = manifest.benchmark.model_dump(mode="json") if manifest.benchmark else None
    if (recorded is None) != (declared is None) or (
        recorded is not None
        and Benchmark.model_validate(recorded).model_dump(mode="json") != declared
    ):
        raise EvidenceError("tampered", "the manifest benchmark is not the result's benchmark")
    if (
        result.get("engine_sha256") != manifest.engine.engine_sha256
        or result.get("dataset") != manifest.dataset.sha256
    ):
        raise EvidenceError(
            "tampered", "engine or dataset identity differs between result and manifest"
        )


def _validate_native(manifest: Manifest, files: dict[str, bytes], issued: frozenset[str], used: frozenset[str],
                     ex5_allowlist: frozenset[str]) -> None:  # fmt: skip
    engine, identity = manifest.engine, manifest.identity
    if engine.kind != "mt5_strategy_tester" or not engine.ex5_sha256 or not engine.terminal_build:
        raise EvidenceError(
            "invalid_engine", "a native bundle names the EX5 sha256 and the terminal build"
        )
    if identity.nonce is None or identity.package_id is None or identity.nonce not in issued:
        raise EvidenceError("unknown_nonce", "the nonce was not issued with a package")
    if identity.nonce in used:
        raise EvidenceError("reused_nonce", "this package was already imported")
    if engine.ex5_sha256 not in ex5_allowlist:
        raise EvidenceError("unknown_ex5", "the EX5 is not in the allow-list")
    if identity.config_sha256 != sha256(files["tester.ini"]):
        raise EvidenceError("tampered", "config_sha256 is not the tester.ini sha256")
    if _ini_to_date(files["tester.ini"]) >= PROTECTED_FROM:
        raise EvidenceError("holdout_refused", "the tester ToDate reaches the protected boundary")
    package = _strict_json(files["package_manifest.json"], "package_manifest.json")
    if package.get("package_id") != identity.package_id or package.get("nonce") != identity.nonce:
        raise EvidenceError("tampered", "the package manifest names another package or nonce")
    _strict_json(files["run.json"], "run.json")

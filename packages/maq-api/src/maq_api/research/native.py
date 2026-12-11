"""H8: native MT5 research integration over the EXISTING pieces (no second engine, registry or package format).

Chain: registered version (immutable ``techi-strategy`` spec) -> capability report -> native plan -> the existing
``windows_package.PackageSpec`` / ``build_package`` (``techi-windows-test-package/1``) -> manual Windows run ->
``seal_collection`` (``techi-research-evidence/1``, source ``mt5_native_tester``) -> ``compare`` (parity report) ->
``summary`` (read only, for the API / UI).

Honest state (nothing here runs Windows or MT5). The allow-listed research EX5s are a fixed-strategy scalp research EA
(``InpStrategy`` selects a built-in strategy id) and a history probe; ``TechiStrategyEA`` (role
``execution_reference``) is never accepted in a research package. The ONE executor registered in ``NATIVE_EXECUTORS``
is the native research interpreter ``TechiSpecResearchEA`` (``research.native_interpreter``, sources in
``tools/mt5/research/MQL5``): one EA for every supported techi-strategy/1 specification. Its EX5 (compiled once on
Windows) passed the H8 functional acceptance and is recorded here AND in ``config/research/ex5_allowlist.json`` (role
``research_executor``) by a reviewed change; a supported version is then ``native_package_eligible`` (a research package
only). Native ACCEPTANCE of a version still needs imported native evidence compared within tolerance (``accepted``).

Capability. The D-C1 parity rule (``candidates.mql5_parity``, unchanged) records which indicator definitions have a
recorded equality between the canonical formulas and MT5's BUILT-IN indicators (iMA / iRSI / iATR, C-01..C-03, on an
MT5 export); it guards the MQL5 execution path (``ea.service``) and the generator labels. An executor with
``indicator_rule = "canonical_interpreter"`` (the spec interpreter) calls no built-in indicator: it computes the
canonical formulas itself from the tester's bars (``Series.mqh``, proven equal to ``factory.indicators`` by the
reference model), so for it the indicator list of D-C1 is not the question; its own declared feature matrix
(``native_interpreter.unsupported``: exact reasons) decides, and the D-C1 result is still reported
(``mql5_parity_verified``, ``gaps``) for its original purpose. Any other executor keeps the D-C1 rule as before.
Eligible also needs an accepted executor. Tolerances of the comparison are declared up front; the comparison itself
is reporting only. F2 (fusion plan): ``accepted`` derives, on read, the native acceptance of a version (accepted
executor EX5, listed as ``research_executor`` in the configured allow-list, + imported native evidence + every
comparison within the declared tolerances); ``factory.promotion`` / ``factory.lifecycle``
(``mark_demo_eligible``) and ``ea.service`` (a ``qualified_paper`` start) require it. Missing = ``unavailable``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.factory import campaign as factory_campaign
from maq_api.factory import candidates
from maq_api.factory.spec import FORMAT as spec_format_v1
from maq_api.research import evidence
from maq_api.research import native_interpreter as interp
from maq_api.research import windows_package as wp
from maq_api.research.evidence import canonical, sha256

CAPABILITY_FORMAT: Final = "techi-native-capability/1"
PLAN_FORMAT: Final = "techi-native-plan/1"
COMPARISON_FORMAT: Final = "techi-native-vs-python/1"
SUMMARY_FORMAT: Final = "techi-native-summary/1"

RESEARCH_ENGINE_ONLY: Final = "research_engine_only"
NO_EXECUTOR: Final = "mql5_verified_no_research_executor"
INTERPRETER_UNSUPPORTED: Final = "native_interpreter_unsupported"
EXECUTOR_PENDING: Final = "native_executor_pending_acceptance"
ELIGIBLE: Final = "native_package_eligible"
ACCEPTED: Final = "accepted"
PENDING: Final = "pending_windows_acceptance"

#: Declared BEFORE any native run and recorded in every report (never tuned after seeing a result, never a gate).
DEFAULT_TOLERANCES: Final = {
    "trades": {"rel": 0.05, "abs_min": 1},  # |native - python| <= max(abs_min, rel * python)
    "net": {"rel": 0.10, "abs_min": 1.0},  # account currency
    "max_drawdown": {"rel": 0.10, "abs_min": 1.0},  # account currency
}
#: Native fills, spreads and swaps differ from the Docker cost model by construction; a difference is information.
SPREAD_MODE: Final = "tester_history_spread"


class NativeError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Executor:
    """A reviewed research EX5 that executes a techi-strategy spec. ``input_map`` is pure and deterministic.

    ``ex5_sha256`` None = the EX5 is not accepted yet (``state`` pending): the executor is known (its capability and
    source identity are reported) but no plan or package can use it. ``supports`` lists the interpreter's exact
    reasons a spec cannot run (empty = supported); ``data_files`` are the files the EA reads (``MQL5\\Files``);
    ``run_inputs`` the inputs a plan supplies (``check_run_inputs`` validates them)."""

    name: str
    ex5_sha256: str | None
    expert_path: str
    spec_formats: tuple[str, ...]
    input_map: Callable[[Mapping[str, Any]], dict[str, bool | int | float | str]]
    supports: Callable[[Mapping[str, Any]], list[dict[str, str]]] | None = None
    data_files: Callable[[Mapping[str, Any]], dict[str, bytes]] | None = None
    data_install: Mapping[str, str] = field(default_factory=dict)
    run_inputs: tuple[str, ...] = ()
    check_run_inputs: Callable[[Mapping[str, Any], Mapping[str, Any]], list[str]] | None = None
    allowlist_role: str = "research"
    state: str = ACCEPTED
    differences: tuple[str, ...] = ()
    #: "d_c1_parity": the D-C1 indicator allow-list applies (executors that rely on MT5 built-in indicator parity);
    #: "canonical_interpreter": the EA computes the canonical formulas itself (no built-in indicator call)
    indicator_rule: str = "d_c1_parity"

    @property
    def accepted(self) -> bool:
        return self.state == ACCEPTED and self.ex5_sha256 is not None


#: The native research interpreter (techi-spec-interpreter/1). H8 Rev3 functional acceptance 11/11 PASS, accepted with
#: documented limitations by the operator 2026-12-11 (functional only, never a qualification): ``ex5_sha256`` = the EX5
#: compiled once on Windows (MetaEditor 6386, source tree 93d1af0e...), the same sha256 as its ``research_executor``
#: entry in ``config/research/ex5_allowlist.json``. Research evidence only: no lock, order path or permission changes.
SPEC_INTERPRETER: Final = Executor(
    name=interp.EX5_NAME, ex5_sha256="2c7971f834e55402a8b020dbabfaf4c668da27d4b93f956e2ef6e3982937e191", expert_path=interp.EXPERT_PATH, spec_formats=(spec_format_v1,),
    input_map=interp.input_map, supports=interp.unsupported, data_files=interp.data_files,
    data_install={interp.SPEC_DATA_FILE: interp.SPEC_INSTALL_AS}, run_inputs=interp.RUN_INPUTS,
    check_run_inputs=interp.check_run_inputs, allowlist_role="research_executor", state=ACCEPTED,
    differences=interp.NATIVE_DIFFERENCES, indicator_rule="canonical_interpreter")  # fmt: skip

#: Adding or accepting one is a reviewed change next to the allow-list entry.
NATIVE_EXECUTORS: Final[dict[str, Executor]] = {"techi_spec_interpreter": SPEC_INTERPRETER}


def load_allowlist(path: Path) -> dict[str, dict[str, Any]]:
    """The allow-list entries by EX5 sha256 (read only; the file changes only by review)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != "techi-ex5-allowlist/1":
        raise NativeError("allowlist_format")
    return {e["ex5_sha256"]: e for e in data["entries"]}


def spec_sha256(spec: Mapping[str, Any]) -> str:
    """The version's content hash: ``StrategySpec.version_id`` when the spec loads, else the canonical sha256."""
    from maq_api.factory import spec as strategy_spec

    try:
        return strategy_spec.load(dict(spec)).version_id()
    except Exception:
        return sha256(canonical(dict(spec)))


# ---------------------------------------------------------------------------- 1. capability / parity report
def _gaps(spec: Mapping[str, Any], parity: Mapping[str, Any]) -> list[dict[str, str]]:
    gaps: list[dict[str, str]] = []
    if spec.get("format") != spec_format_v1:
        gaps.append({"element": "format", "code": "format_not_verified", "detail": str(spec.get("format"))})
    verified = [json.dumps(dict(v), sort_keys=True) for v in parity.values()]
    for name, definition in sorted((spec.get("indicators") or {}).items()):
        if json.dumps(dict(definition), sort_keys=True) not in verified:
            kind = "h1_indicator" if str(name).endswith("_h1") or definition.get("timeframe") else "indicator"
            gaps.append({"element": f"indicators.{name}", "code": f"{kind}_not_mql5_verified",
                         "detail": json.dumps(dict(definition), sort_keys=True)})  # fmt: skip
    if ((spec.get("filters") or {}).get("time_window")) is not None:
        gaps.append({"element": "filters.time_window", "code": "time_window_not_mql5_verified", "detail": ""})
    return gaps


def capability_report(spec: Mapping[str, Any], *, version_id: str | None = None,
                      parity: Mapping[str, Any] | None = None,
                      executors: Mapping[str, Executor] | None = None) -> dict[str, Any]:  # fmt: skip
    """Structured native capability of ONE registered version. ``status``:

    * ``research_engine_only``: at least one D-C1 parity gap (``gaps`` lists each element) for an executor that relies
      on MT5 built-in indicator parity, or no executor runs the format; no native package;
    * ``mql5_verified_no_research_executor``: no gap, but no registered research EX5 executes this spec format;
    * ``native_interpreter_unsupported``: no parity gap, but the executor's interpreter does not support every element
      (``interpreter_gaps``: element, exact code, detail);
    * ``native_executor_pending_acceptance``: fully supported, but the executor's EX5 is not accepted yet;
    * ``native_package_eligible``: no gap, fully supported and an accepted executor (``executor`` names it).

    ``indicator_rule`` says which indicator rule decided: ``d_c1_parity`` (the allow-list) or ``canonical_interpreter``
    (the interpreter's feature matrix; the D-C1 result stays reported in ``mql5_parity_verified`` / ``gaps``).
    """
    parity = factory_campaign.PARITY_INDICATORS if parity is None else parity
    executors = NATIVE_EXECUTORS if executors is None else executors
    rule = candidates.mql5_parity(spec, parity)  # THE parity rule (D-C1); the gaps below are its structured form
    gaps = _gaps(spec, parity)
    matching = [e for e in executors.values() if spec.get("format") in e.spec_formats]
    executor = next((e for e in matching if e.accepted), matching[0] if matching else None)
    interpreter_gaps = (executor.supports(spec) if executor and executor.supports else []) if executor else []
    canonical = executor is not None and executor.indicator_rule == "canonical_interpreter"
    if not canonical and (gaps or not rule["verified"]):
        status = RESEARCH_ENGINE_ONLY
        reasons = list(rule["reasons"])
    elif executor is None:
        status = NO_EXECUTOR
        reasons = ["no allow-listed research EX5 executes techi-strategy specs (TechiScalpResearchEA runs built-in "
                   "strategy ids; TechiStrategyEA is execution_reference and never enters a research package)"]  # fmt: skip
    elif interpreter_gaps:
        status = INTERPRETER_UNSUPPORTED
        reasons = [f"{g['code']} ({g['element']})" for g in interpreter_gaps]
    elif not executor.accepted:
        status = EXECUTOR_PENDING
        reasons = [f"the research executor {executor.name} is registered but its EX5 is not accepted (compile on "
                   "Windows + functional acceptance + reviewed allow-list entry pending)"]  # fmt: skip
    else:
        status, reasons = ELIGIBLE, []
    return {"format": CAPABILITY_FORMAT, "version_id": version_id or spec_sha256(spec),
            "spec_sha256": spec_sha256(spec), "spec_format": spec.get("format"), "status": status,
            "native_package": status == ELIGIBLE, "mql5_parity_verified": bool(rule["verified"]), "gaps": gaps,
            "reasons": reasons, "executor": executor.name if executor and status == ELIGIBLE else None,
            "executor_candidate": executor.name if executor else None,
            "executor_state": executor.state if executor else None, "interpreter_gaps": interpreter_gaps,
            "native_differences": list(executor.differences) if executor else [],
            "indicator_rule": "canonical_interpreter" if canonical else "d_c1_parity",
            "parity_allow_list": sorted(parity)}  # fmt: skip


# ---------------------------------------------------------------------------- 2. deterministic native plan
def plan(spec: Mapping[str, Any], *, version_id: str, executor: Executor, allowlist: Mapping[str, Mapping[str, Any]],
         package_id: str, symbol: str, period: str, d_window: tuple[date, date], from_date: date, to_date: date,
         model: int = 4, deposit: float = 10000, leverage: int = 100, currency: str = "USD",
         cost_model_sha256: str | None = None, job_spec_sha256: str | None = None,
         data_reference: str = "authorized D window",
         run_inputs: Mapping[str, bool | int | float | str] | None = None) -> tuple[wp.PackageSpec, dict[str, Any]]:  # fmt: skip
    """The ``PackageSpec`` plus the plan record (hashes of the spec, the EX5 reference and the settings).

    Refuses a version with parity gaps or unsupported elements, an executor whose EX5 is not accepted, an EX5 that is
    not an allow-listed entry of the executor's role (``research``, or ``research_executor`` for the spec interpreter;
    ``execution_reference`` never), a symbol / period other than the spec's instrument / timeframe, run inputs that are
    not exactly the executor's, and a run window outside the authorized D window (``d_start <= from_date < to_date <=
    d_end``; ``PackageSpec`` then also keeps ``to_date <= 2026-08-08``). Pure: the same arguments give the same bytes.
    The executor's data files (the specification file) are bound by sha256 in ``PackageSpec.data_files``; their bytes
    come from ``package_files``."""
    cap = capability_report(spec, version_id=version_id, executors={executor.name: executor})
    if not cap["native_package"]:
        raise NativeError(cap["status"], "; ".join(cap["reasons"]) or "no native package")
    entry = allowlist.get(executor.ex5_sha256 or "")
    if entry is None or entry.get("role") != executor.allowlist_role or entry.get("role") == "execution_reference":
        raise NativeError("ex5_not_allow_listed",
                          f"the EX5 must be an allow-listed role={executor.allowlist_role} entry")  # fmt: skip
    if spec.get("timeframe") is not None and period != spec.get("timeframe"):
        raise NativeError("period_mismatch", f"period {period} is not the spec timeframe {spec.get('timeframe')}")
    if spec.get("instrument") is not None and symbol != spec.get("instrument"):
        raise NativeError("symbol_mismatch", f"symbol {symbol} is not the spec instrument {spec.get('instrument')}")
    extra = dict(run_inputs or {})
    if set(extra) != set(executor.run_inputs):
        raise NativeError("run_inputs", f"run inputs must be exactly {sorted(executor.run_inputs)}")
    problems = executor.check_run_inputs(spec, extra) if executor.check_run_inputs else []
    if problems:
        raise NativeError("run_inputs", "; ".join(problems))
    inputs = executor.input_map(spec)
    if set(inputs) & set(extra):
        raise NativeError("run_inputs", "a run input repeats a spec input")
    d_start, d_end = d_window
    if not (d_start <= from_date < to_date <= d_end):
        raise NativeError("window_outside_d", f"{from_date}..{to_date} is not inside {d_start}..{d_end}")
    files = package_files(spec, executor)
    try:
        package = wp.PackageSpec.model_validate({
            "package_id": package_id, "expert_path": executor.expert_path, "symbol": symbol, "period": period,
            "model": model, "from_date": from_date, "to_date": to_date, "deposit": deposit, "currency": currency,
            "leverage": leverage, "inputs": {**inputs, **extra}, "strategy_version": version_id,
            "data_files": {name: {"install_as": executor.data_install[name], "sha256": sha256(data)}
                           for name, data in files.items()},
            "cost_model_sha256": cost_model_sha256, "job_spec_sha256": job_spec_sha256,
            "data_authorization": "authorized_dev", "data_reference": data_reference,
            "revision": wp.CURRENT_REVISION})  # fmt: skip
    except (ValueError, KeyError) as error:
        raise NativeError("invalid_package_spec", str(error)) from error
    record = {"format": PLAN_FORMAT, "version_id": version_id, "spec_sha256": spec_sha256(spec),
              "capability_status": cap["status"], "executor": executor.name, "ex5_sha256": executor.ex5_sha256,
              "ex5_allowlist_name": entry.get("name"), "ex5_role": entry.get("role"),
              "tester": {"model": model, "model_name": wp.MODELS[model], "deposit": deposit, "leverage": leverage,
                         "currency": currency, "spread_mode": SPREAD_MODE, "from_date": from_date.isoformat(),
                         "to_date": to_date.isoformat(), "d_window": [d_start.isoformat(), d_end.isoformat()]},
              "tester_ini_sha256": sha256(wp.tester_ini(package)), "set_sha256": sha256(wp.preset(package)),
              "package_spec_sha256": sha256(canonical(package.model_dump(mode="json")))}  # fmt: skip
    if files:  # absent for an executor without data files: the earlier record, byte for byte
        record["data_files"] = {name: sha256(data) for name, data in sorted(files.items())}
    if executor.differences:
        record["native_differences"] = list(executor.differences)
    record["plan_sha256"] = sha256(canonical(record))
    return package, record


def package_files(spec: Mapping[str, Any], executor: Executor) -> dict[str, bytes]:
    """The data files the executor's EA reads for this version (the spec interpreter: ``spec.json``)."""
    return dict(executor.data_files(spec)) if executor.data_files else {}


# ---------------------------------------------------------------------------- 3. evidence validation + comparison
def validate_native_evidence(bundle: bytes, *, issued_nonces: frozenset[str], used_nonces: frozenset[str],
                             ex5_allowlist: frozenset[str]) -> dict[str, Any]:  # fmt: skip
    """``evidence.validate`` for a native bundle, as data: ``{"ok": bool, "code": str | None, "manifest": ...}``."""
    try:
        manifest = evidence.validate(bundle, issued_nonces=issued_nonces, used_nonces=used_nonces,
                                     ex5_allowlist=ex5_allowlist)  # fmt: skip
    except evidence.EvidenceError as error:
        return {"ok": False, "code": error.code, "detail": str(error), "manifest": None}
    if manifest.source != "mt5_native_tester":
        return {"ok": False, "code": "not_native", "detail": manifest.source, "manifest": None}
    return {"ok": True, "code": None, "detail": "", "manifest": manifest.model_dump(mode="json")}


def _within(native: float, python: float, tol: Mapping[str, float]) -> tuple[float, float, bool]:
    delta = native - python
    allowed = max(float(tol["abs_min"]), float(tol["rel"]) * abs(python))
    return delta, allowed, abs(delta) <= allowed


def compare(python: Mapping[str, Any], native: Mapping[str, Any], *,
            tolerances: Mapping[str, Mapping[str, float]] | None = None) -> dict[str, Any]:  # fmt: skip
    """Python (``docker_engine``) vs native evidence manifests of the SAME strategy version and window.

    Reporting only: the verdict is ``within_tolerance`` / ``outside_tolerance`` / ``not_comparable`` and changes no
    gate, status or qualification. The sources stay non-equivalent (IRE-5)."""
    tol = dict(DEFAULT_TOLERANCES if tolerances is None else tolerances)
    blockers: list[str] = []
    if python.get("source") != "docker_engine" or native.get("source") != "mt5_native_tester":
        blockers.append("sources must be docker_engine (python) and mt5_native_tester (native)")
    pid, nid = python.get("identity", {}), native.get("identity", {})
    if pid.get("strategy_version") != nid.get("strategy_version"):
        blockers.append("strategy_version differs")
    pd, nd = python.get("dataset", {}), native.get("dataset", {})
    if (pd.get("window_start"), pd.get("window_end")) != (nd.get("window_start"), nd.get("window_end")):
        blockers.append("dataset window differs")
    if pd.get("instrument") != nd.get("instrument") or pd.get("timeframe") != nd.get("timeframe"):
        blockers.append("instrument or timeframe differs")
    rows: dict[str, Any] = {}
    outside = False
    for key in ("trades", "net", "max_drawdown"):
        p, n = python.get("metrics", {}).get(key), native.get("metrics", {}).get(key)
        if p is None or n is None:
            rows[key] = {"python": p, "native": n, "status": "not_reported"}
            blockers.append(f"{key} not reported by one side")
            continue
        delta, allowed, ok = _within(float(n), float(p), tol[key])
        outside |= not ok
        rows[key] = {"python": p, "native": n, "delta": round(delta, 6), "allowed": round(allowed, 6),
                     "status": "within" if ok else "outside"}  # fmt: skip
    verdict = "not_comparable" if blockers else ("outside_tolerance" if outside else "within_tolerance")
    body = {"format": COMPARISON_FORMAT, "tolerances": tol, "tolerances_sha256": sha256(canonical(tol)),
            "strategy_version": nid.get("strategy_version"), "python_evidence_id": python.get("evidence_id"),
            "native_evidence_id": native.get("evidence_id"), "metrics": rows, "verdict": verdict,
            "blockers": blockers, "gate_effect": "none",
            "notes": ["reporting only: not a gate, not a qualification, sources stay non-equivalent",
                      "native spread/commission/swap come from the tester, python from the cost model"]}  # fmt: skip
    body["report_sha256"] = sha256(canonical(body))
    return body


# ---------------------------------------------------------------------------- 4. read-only summary
def summary(spec: Mapping[str, Any], *, version_id: str | None = None, plan_record: Mapping[str, Any] | None = None,
            comparison: Mapping[str, Any] | None = None, native_evidence_id: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Read-only JSON for the API / UI (``techi-native-summary/1``). Stages are facts of what exists; absent = null
    (never inferred). ``qualification`` is always ``none``: native evidence is a reference, never a trial."""
    cap = capability_report(spec, version_id=version_id)
    stages = {"capability": cap["status"], "plan": plan_record.get("plan_sha256") if plan_record else None,
              "native_evidence_id": native_evidence_id,
              "comparison": comparison.get("verdict") if comparison else None}  # fmt: skip
    return {"format": SUMMARY_FORMAT, "version_id": cap["version_id"], "capability": cap, "plan": dict(plan_record or {}) or None,
            "comparison": dict(comparison) if comparison else None, "stages": stages, "qualification": "none",
            "native_execution_claimed": False}  # fmt: skip


# ---------------------------------------------------------------------------- 5. native acceptance (F2, derived)
ACCEPTANCE_FORMAT: Final = "techi-native-acceptance/1"
UNAVAILABLE: Final = "unavailable"
OUTSIDE_TOLERANCE: Final = "outside_tolerance"
#: The reviewed allow-list file acceptance reads (``MAQ_RESEARCH_EX5_ALLOWLIST``); set by ``maq_api.app.create_app``.
#: Not configured, unreadable or invalid = no allow-listed executor (fail closed).
_ALLOWLIST: dict[str, Path | None] = {"path": None}


def configure_allowlist(path: Path | None) -> None:
    """Bind the reviewed EX5 allow-list file (the app's ``research_ex5_allowlist`` setting)."""
    _ALLOWLIST["path"] = path


def configured_allowlist() -> frozenset[str] | None:
    """The ``research_executor`` EX5 sha256s of the configured allow-list; None when it is not configured or cannot be
    read / validated (fail closed: acceptance is then ``unavailable``). Pending entries never count."""
    from maq_api.research import ex5_allowlist

    path = _ALLOWLIST["path"]
    if path is None:
        return None
    try:
        return ex5_allowlist.hashes(path, role="research_executor")
    except Exception:  # unreadable or invalid: never an accepted executor
        return None


def _as_manifest(row: Any) -> dict[str, Any]:
    """The comparison view of one imported ``research_evidence`` row (columns only; nothing is re-parsed)."""

    def iso(value: datetime | None) -> str | None:
        if value is None:
            return None
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()

    metrics = row.metrics if isinstance(row.metrics, Mapping) else {}
    return {"source": row.source, "evidence_id": row.evidence_id,
            "identity": {"strategy_version": row.strategy_version},
            "dataset": {"window_start": iso(row.window_start), "window_end": iso(row.window_end),
                        "instrument": row.instrument, "timeframe": row.timeframe},
            "metrics": {"trades": row.trades, "net": row.net,
                        "max_drawdown": metrics.get("max_drawdown")}}  # fmt: skip


def accepted(session: Session, version_id: str, *, executors: Mapping[str, Executor] | None = None,
             allowlist: frozenset[str] | None = None) -> dict[str, Any]:  # fmt: skip
    """F2: the native acceptance of ONE version (``techi-native-acceptance/1``), derived on read; nothing is written.

    ``accepted`` is True only when ALL hold:

    * an ACCEPTED executor exists (``Executor.accepted``: a reviewed ``ex5_sha256``) AND its EX5 is a
      ``research_executor`` entry of the reviewed allow-list (``allowlist``; None = the configured file,
      ``configured_allowlist``; not configured or unreadable = ``allowlist_unavailable``);
    * imported native evidence (``research_evidence`` source ``mt5_native_tester``, imported only through
      ``research.importer``, which checked the allow-list and the issued package) of this version ran THAT EX5;
    * EVERY such native record has a ``docker_engine`` counterpart (same version, window, instrument and timeframe;
      the newest one) and compares ``within_tolerance`` (``compare`` with the pre-declared ``DEFAULT_TOLERANCES``).
      No cherry-picking: one record outside the tolerances refuses (``outside_tolerance``), one without a counterpart
      (``no_comparable_python_evidence``), not comparable (``not_comparable``) or malformed (``malformed_evidence``)
      refuses too.

    Anything missing is ``unavailable`` with a reason code; it never raises on malformed evidence and acceptance is
    never inferred. While the interpreter's EX5 is pending (``ex5_sha256`` None) every version is ``unavailable``."""
    from sqlalchemy import select

    from maq_api.db.models import ResearchEvidence

    executors = NATIVE_EXECUTORS if executors is None else executors
    allowed = configured_allowlist() if allowlist is None else allowlist
    candidates = {e.ex5_sha256: e.name for e in executors.values() if e.accepted and e.ex5_sha256}
    shas = {sha: name for sha, name in candidates.items() if allowed is not None and sha in allowed}
    body: dict[str, Any] = {"format": ACCEPTANCE_FORMAT, "strategy_version": version_id, "accepted": False,
                            "status": UNAVAILABLE, "reason": None, "executors": sorted(shas.values()),
                            "native_evidence": [], "comparisons": [], "tolerances": dict(DEFAULT_TOLERANCES),
                            "gate": "native_evidence", "derived": True, "lifts_lock": False}  # fmt: skip
    if not candidates:
        body["reason"] = "executor_not_accepted"
        return body
    if allowed is None:
        body["reason"] = "allowlist_unavailable"
        return body
    if not shas:
        body["reason"] = "executor_not_allow_listed"
        return body
    rows = list(session.scalars(select(ResearchEvidence).where(ResearchEvidence.strategy_version == version_id)
                                .order_by(ResearchEvidence.imported_at.desc(), ResearchEvidence.evidence_id)))  # fmt: skip
    natives = [r for r in rows if r.source == "mt5_native_tester" and r.ex5_sha256 in shas]
    body["native_evidence"] = [r.evidence_id for r in natives]
    if not natives:
        body["reason"] = "no_native_evidence"
        return body
    pythons = [r for r in rows if r.source == "docker_engine"]
    verdicts: list[str] = []
    for native in natives:
        python = next((p for p in pythons if (p.window_start, p.window_end, p.instrument, p.timeframe)
                       == (native.window_start, native.window_end, native.instrument, native.timeframe)), None)  # fmt: skip
        entry: dict[str, Any] = {"native_evidence_id": native.evidence_id,
                                 "python_evidence_id": python.evidence_id if python is not None else None,
                                 "executor": shas[native.ex5_sha256 or ""], "verdict": None, "report_sha256": None}  # fmt: skip
        if python is None:
            entry["verdict"] = "no_counterpart"
        else:
            try:
                report = compare(_as_manifest(python), _as_manifest(native))
                entry["verdict"], entry["report_sha256"] = report["verdict"], report["report_sha256"]
            except (TypeError, ValueError, KeyError, AttributeError):  # non-numeric / malformed metrics
                entry["verdict"] = "malformed"
        verdicts.append(str(entry["verdict"]))
        body["comparisons"].append(entry)
    if OUTSIDE_TOLERANCE in verdicts:
        body["status"], body["reason"] = OUTSIDE_TOLERANCE, "outside_tolerance"
    elif "malformed" in verdicts:
        body["reason"] = "malformed_evidence"
    elif "no_counterpart" in verdicts:
        body["reason"] = "no_comparable_python_evidence"
    elif "not_comparable" in verdicts:
        body["reason"] = "not_comparable"
    elif verdicts and all(v == "within_tolerance" for v in verdicts):
        body["status"], body["accepted"] = ACCEPTED, True
    else:  # pragma: no cover - every verdict is handled above
        body["reason"] = "not_comparable"
    return body

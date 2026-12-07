"""H8: native MT5 research integration over the EXISTING pieces (no second engine, registry or package format).

Chain: registered version (immutable ``techi-strategy`` spec) -> capability report -> native plan -> the existing
``windows_package.PackageSpec`` / ``build_package`` (``techi-windows-test-package/1``) -> manual Windows run ->
``seal_collection`` (``techi-research-evidence/1``, source ``mt5_native_tester``) -> ``compare`` (parity report) ->
``summary`` (read only, for the API / UI).

Honest state (nothing here runs Windows or MT5): ``NATIVE_EXECUTORS`` is EMPTY. The allow-listed research EX5s are a
fixed-strategy scalp research EA (``InpStrategy`` selects a built-in strategy id, it does not read a techi-strategy spec)
and a history probe; the only EA that executes techi-strategy manifests (``TechiStrategyEA``) has role
``execution_reference`` and is never accepted in a research package. So no registered version can have a native
package until a reviewed research EX5 that executes specs is added to ``config/research/ex5_allowlist.json`` AND
registered here with its input mapping. Parity gaps are reported by ``candidates.mql5_parity`` (one rule, reused).
Tolerances of the comparison are declared up front and are reporting only: never a gate.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final

from maq_api.factory import campaign as factory_campaign
from maq_api.factory import candidates
from maq_api.factory.spec import FORMAT as spec_format_v1
from maq_api.research import evidence
from maq_api.research import windows_package as wp
from maq_api.research.evidence import canonical, sha256

CAPABILITY_FORMAT: Final = "techi-native-capability/1"
PLAN_FORMAT: Final = "techi-native-plan/1"
COMPARISON_FORMAT: Final = "techi-native-vs-python/1"
SUMMARY_FORMAT: Final = "techi-native-summary/1"

RESEARCH_ENGINE_ONLY: Final = "research_engine_only"
NO_EXECUTOR: Final = "mql5_verified_no_research_executor"
ELIGIBLE: Final = "native_package_eligible"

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
    """A reviewed research EX5 that executes a techi-strategy spec. ``input_map`` is pure and deterministic."""

    name: str
    ex5_sha256: str
    expert_path: str
    spec_formats: tuple[str, ...]
    input_map: Callable[[Mapping[str, Any]], dict[str, bool | int | float | str]]


#: Empty on purpose (see the module docstring). Adding one is a reviewed change next to the allow-list entry.
NATIVE_EXECUTORS: Final[dict[str, Executor]] = {}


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

    * ``research_engine_only``: at least one parity gap (``gaps`` lists each element); no native package;
    * ``mql5_verified_no_research_executor``: no gap, but no registered research EX5 executes this spec format;
    * ``native_package_eligible``: no gap and a reviewed executor exists (``executor`` names it).
    """
    parity = factory_campaign.PARITY_INDICATORS if parity is None else parity
    executors = NATIVE_EXECUTORS if executors is None else executors
    rule = candidates.mql5_parity(spec, parity)  # THE parity rule (D-C1); the gaps below are its structured form
    gaps = _gaps(spec, parity)
    executor = next((e for e in executors.values() if spec.get("format") in e.spec_formats), None)
    if gaps or not rule["verified"]:
        status = RESEARCH_ENGINE_ONLY
        reasons = list(rule["reasons"])
    elif executor is None:
        status = NO_EXECUTOR
        reasons = ["no allow-listed research EX5 executes techi-strategy specs (TechiScalpResearchEA runs built-in "
                   "strategy ids; TechiStrategyEA is execution_reference and never enters a research package)"]  # fmt: skip
    else:
        status, reasons = ELIGIBLE, []
    return {"format": CAPABILITY_FORMAT, "version_id": version_id or spec_sha256(spec),
            "spec_sha256": spec_sha256(spec), "spec_format": spec.get("format"), "status": status,
            "native_package": status == ELIGIBLE, "mql5_parity_verified": bool(rule["verified"]), "gaps": gaps,
            "reasons": reasons, "executor": executor.name if executor and status == ELIGIBLE else None,
            "parity_allow_list": sorted(parity)}  # fmt: skip


# ---------------------------------------------------------------------------- 2. deterministic native plan
def plan(spec: Mapping[str, Any], *, version_id: str, executor: Executor, allowlist: Mapping[str, Mapping[str, Any]],
         package_id: str, symbol: str, period: str, d_window: tuple[date, date], from_date: date, to_date: date,
         model: int = 4, deposit: float = 10000, leverage: int = 100, currency: str = "USD",
         cost_model_sha256: str | None = None, job_spec_sha256: str | None = None,
         data_reference: str = "authorized D window") -> tuple[wp.PackageSpec, dict[str, Any]]:  # fmt: skip
    """The ``PackageSpec`` plus the plan record (hashes of the spec, the EX5 reference and the settings).

    Refuses a version with parity gaps, an EX5 that is not an allow-listed ``research`` entry, and a run window
    outside the authorized D window (``d_start <= from_date < to_date <= d_end``; ``PackageSpec`` then also keeps
    ``to_date <= 2026-08-08``). Pure: the same arguments give the same bytes."""
    cap = capability_report(spec, version_id=version_id, executors={executor.name: executor})
    if not cap["native_package"]:
        raise NativeError(cap["status"], "; ".join(cap["reasons"]) or "no native package")
    entry = allowlist.get(executor.ex5_sha256)
    if entry is None or entry.get("role") != "research":
        raise NativeError("ex5_not_allow_listed", "the EX5 must be an allow-listed role=research entry")
    d_start, d_end = d_window
    if not (d_start <= from_date < to_date <= d_end):
        raise NativeError("window_outside_d", f"{from_date}..{to_date} is not inside {d_start}..{d_end}")
    try:
        package = wp.PackageSpec.model_validate({
            "package_id": package_id, "expert_path": executor.expert_path, "symbol": symbol, "period": period,
            "model": model, "from_date": from_date, "to_date": to_date, "deposit": deposit, "currency": currency,
            "leverage": leverage, "inputs": executor.input_map(spec), "strategy_version": version_id,
            "cost_model_sha256": cost_model_sha256, "job_spec_sha256": job_spec_sha256,
            "data_authorization": "authorized_dev", "data_reference": data_reference,
            "revision": wp.CURRENT_REVISION})  # fmt: skip
    except ValueError as error:
        raise NativeError("invalid_package_spec", str(error)) from error
    record = {"format": PLAN_FORMAT, "version_id": version_id, "spec_sha256": spec_sha256(spec),
              "capability_status": cap["status"], "executor": executor.name, "ex5_sha256": executor.ex5_sha256,
              "ex5_allowlist_name": entry.get("name"), "ex5_role": entry.get("role"),
              "tester": {"model": model, "model_name": wp.MODELS[model], "deposit": deposit, "leverage": leverage,
                         "currency": currency, "spread_mode": SPREAD_MODE, "from_date": from_date.isoformat(),
                         "to_date": to_date.isoformat(), "d_window": [d_start.isoformat(), d_end.isoformat()]},
              "tester_ini_sha256": sha256(wp.tester_ini(package)), "set_sha256": sha256(wp.preset(package)),
              "package_spec_sha256": sha256(canonical(package.model_dump(mode="json")))}  # fmt: skip
    record["plan_sha256"] = sha256(canonical(record))
    return package, record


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

"""MCI (2026-12-14): the trial-ledger FLOOR ``techi-ledger-floor/1``: the global (N_sel, N_raw, FS-1 looks) and
confirmatory (N_conf) ledgers survive a rollback or a recovery from an older database backup.

The ledgers are derived from append-only database records. A database restored from a backup taken before some trials
would silently LOWER N_sel / N_raw / N_conf, and so lower the DSR bar. ``FLOOR`` is the latest reviewed production
snapshot (``docs/evidence/ledger/LEDGER_SNAPSHOTS.jsonl``, append-only; a test pins FLOOR to its last line). Any
recomputed ledger below the floor is ``ledger_regressed``: ``trial_ledger.binding_n_sel`` refuses (fail closed, no DSR
at a reduced burden) and G4-C refuses a result. Recovery = restore the missing records (never lower the floor).
A new floor is a reviewed change after a new snapshot (``maq-api research-ledger snapshot``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

FORMAT: Final = "techi-ledger-floor/1"
FLOOR: Final[Mapping[str, Any]] = {
    "at": "2026-12-14T17:55:00Z", "release": "v03.20.0-rc1", "n_sel": 4649, "n_raw": 5463, "n_conf": 0,
    "components": {"factor_looks": 72, "factor_executions": 72, "evolution_screened_hypotheses": 4374,
                   "research_trials": 401, "factory_runs": 270},
}  # fmt: skip
_TEST_FLOOR: dict[str, Any] | None = None  # pytest seam only (``use_test_floor``)


def floor() -> Mapping[str, Any]:
    return FLOOR if _TEST_FLOOR is None else _TEST_FLOOR


def use_test_floor(value: dict[str, Any] | None) -> None:
    """TEST-ONLY: synthetic databases sit below the production floor; raises outside pytest."""
    import sys

    if "pytest" not in sys.modules:
        raise RuntimeError("the ledger floor test seam is for tests only")
    global _TEST_FLOOR
    _TEST_FLOOR = value


def regressions(ledger: Mapping[str, Any], *, n_conf: int | None = None) -> list[str]:
    """Every ledger value below the floor (empty = no regression)."""
    f = floor()
    out = [f"ledger_regressed: {k} {ledger.get(k)} < floor {f[k]} ({f['release']})"
           for k in ("n_sel", "n_raw") if int(ledger.get(k) or 0) < int(f[k])]  # fmt: skip
    comps = ledger.get("components") or {}
    out += [f"ledger_regressed: {k} {comps.get(k)} < floor {v}" for k, v in f["components"].items()
            if int(comps.get(k) or 0) < int(v)]  # fmt: skip
    if n_conf is not None and n_conf < int(f["n_conf"]):
        out.append(f"ledger_regressed: n_conf {n_conf} < floor {f['n_conf']}")
    return out


def snapshot(ledger: Mapping[str, Any], *, n_conf: int, release: str, at: str) -> dict[str, Any]:
    """The append-only snapshot line of a COMPLETE ledger (refused when incomplete or regressed)."""
    if ledger.get("status") != "complete":
        raise ValueError("only a complete ledger is snapshotted")
    problems = regressions(ledger, n_conf=n_conf)
    if problems:
        raise ValueError("; ".join(problems))
    keep = ("factory_runs", "research_trials", "methodology_reevaluations", "holdout_looks",
            "evolution_screened_hypotheses", "evolution_executions", "validation_looks", "validation_executions",
            "factor_looks", "factor_executions", "confirmatory_looks")  # fmt: skip
    comps = ledger.get("components") or {}
    return {"at": at, "release": release, "format": ledger.get("format"), "status": "complete",
            "n_sel": ledger["n_sel"], "n_raw": ledger["n_raw"],
            "components": {k: comps[k] for k in keep if k in comps}, "n_conf": n_conf}  # fmt: skip

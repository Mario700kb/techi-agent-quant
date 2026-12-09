"""TEST-ONLY synthetic native acceptance fixture (F2). Never imported by production code.

``accept_natively`` makes a version natively accepted with synthetic records only:

* an executor with the synthetic EX5 sha256 ``SYNTHETIC_EX5`` (state accepted) put into ``native.NATIVE_EXECUTORS``
  by monkeypatch;
* a synthetic reviewed allow-list file (``techi-ex5-allowlist/1``) that lists that EX5 as ``research_executor``,
  bound with ``native.configure_allowlist`` by monkeypatch (``synthetic_allowlist``);
* a ``docker_engine`` / ``mt5_native_tester`` evidence pair of the version on the same window (``evidence_row``),
  the native one bound to a synthetic issued package (the table's binding constraints).
"""

from __future__ import annotations

import atexit
import dataclasses
import json
import shutil
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from maq_api.db.models import ResearchEvidence, ResearchPackageIssue
from maq_api.research import native

SYNTHETIC_EX5 = "e5" * 32
SYNTHETIC_EXECUTOR = "synthetic_test_executor"
WINDOW = datetime(2024, 3, 4, tzinfo=UTC)
_FILES: dict[str, Path] = {}


def write_allowlist(
    path: Path, *, ex5: str = SYNTHETIC_EX5, role: str = "research_executor"
) -> Path:
    """A valid synthetic ``techi-ex5-allowlist/1`` file with one entry."""
    entry = {"ex5_sha256": ex5, "name": "SyntheticSpecResearchEA.ex5", "role": role,
             "source_rev": "synthetic test entry", "compiler": {"metaeditor_build": 1}, "recorded": "2026-12-09",
             "evidence": "synthetic test fixture: never a real EX5", "rebuild_verified": False}  # fmt: skip
    path.write_text(json.dumps({"format": "techi-ex5-allowlist/1", "note": "synthetic test allow-list",
                                "entries": [entry], "pending": []}), encoding="utf-8")  # fmt: skip
    return path


def synthetic_allowlist() -> Path:
    """One synthetic allow-list file per test process (removed at exit)."""
    if "path" not in _FILES:
        folder = Path(tempfile.mkdtemp(prefix="techi-native-allowlist-"))
        atexit.register(shutil.rmtree, folder, True)
        _FILES["path"] = write_allowlist(folder / "ex5_allowlist.json")
    return _FILES["path"]


def evidence_row(eid: str, version: str, source: str, *, net: float, trades: int, drawdown: Any,
                 ex5: str | None, imported_at: datetime, session: Session,
                 window: datetime = WINDOW) -> ResearchEvidence:  # fmt: skip
    """One synthetic imported record with the bindings its source needs (a native one: an issued package)."""
    binding: dict[str, Any]
    if source == "mt5_native_tester":
        session.add(ResearchPackageIssue(package_id=eid, nonce=f"nonce-{eid}", package_sha256=eid, manifest_sha256=eid,
                                         revision=1, ex5_sha256=ex5, holdout_boundary=datetime(2026, 8, 10, tzinfo=UTC),
                                         manifest={}, created_at=WINDOW))  # fmt: skip
        session.flush()
        binding = {
            "package_id": eid,
            "nonce": f"nonce-{eid}",
            "terminal_build": 5000,
            "tester_model": "every_tick",
        }
    else:
        binding = {
            "job_spec_sha256": eid,
            "engine_image": "sha256:" + "e" * 64,
            "engine_sha256": "f" * 64,
        }
    return ResearchEvidence(**binding,
        evidence_id=eid, format="techi-research-evidence/1", source=source, duplicate_key=eid,
        strategy_version=version, config_sha256="0" * 64, engine_kind="mt5" if ex5 else "python",
        ex5_sha256=ex5, instrument="XAUUSD", timeframe="M15", dataset_sha256="1" * 64, window_start=window,
        window_end=window + timedelta(days=30), data_authorization="authorized_dev",
        holdout_boundary=datetime(2026, 8, 10, tzinfo=UTC), trades=trades, net=net,
        metrics={"max_drawdown": drawdown}, eligibility={}, eligibility_status="research_trial",
        engineering_verdict="PASS", financial_verdict="positive", learning_eligible=False, manifest={},
        bundle_sha256=eid[::-1], bundle_bytes=1, storage_ref=eid[:16], generated_at=window, imported_at=imported_at,
    )  # fmt: skip


def accept_natively(session: Session, version: str, monkeypatch: pytest.MonkeyPatch, *, native_net: float = 102.0,
                    executor: bool = True, evidence: bool = True, allowlist: bool = True) -> None:  # fmt: skip
    """TEST ONLY: a synthetic accepted, allow-listed executor and a native / python evidence pair of ``version``."""
    if executor:
        accepted = dataclasses.replace(native.SPEC_INTERPRETER, name=SYNTHETIC_EXECUTOR, ex5_sha256=SYNTHETIC_EX5,
                                       state=native.ACCEPTED)  # fmt: skip
        monkeypatch.setitem(native.NATIVE_EXECUTORS, SYNTHETIC_EXECUTOR, accepted)
    if allowlist:
        monkeypatch.setitem(native._ALLOWLIST, "path", synthetic_allowlist())
    if evidence:
        seed = f"{version[:8]}{native_net:08.1f}".replace(".", "0").replace("-", "1")
        now = datetime(2026, 12, 1, tzinfo=UTC)
        session.add(evidence_row(f"{seed:a<62}py", version, "docker_engine", net=100.0, trades=40, drawdown=20.0,
                                 ex5=None, imported_at=now, session=session))  # fmt: skip
        session.add(evidence_row(f"{seed:b<62}mt", version, "mt5_native_tester", net=native_net, trades=41,
                                 drawdown=20.5, ex5=SYNTHETIC_EX5, imported_at=now + timedelta(minutes=1),
                                 session=session))  # fmt: skip
        session.flush()

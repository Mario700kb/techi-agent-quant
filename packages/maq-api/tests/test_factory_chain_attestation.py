"""v03.4.3 evidence integrity: canonical numbers before hashing and storing, and the row-specific
signed-zero attestation (operator decision 2026-11-25).

Production row 56 was hashed over a trial containing -0.0; PostgreSQL JSONB stored 0.0, so the row no
longer recomputed. These tests reproduce that exact situation (on SQLite by storing the JSONB form,
on PostgreSQL through the real round trip), prove the attestation restores verification for that row
only, and prove that genuine tampering, wrong artifacts, wrong paths, extra differences, duplicates and
missing authorization are all refused, with nothing written on failure."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import FactoryDataset, FactoryStrategyVersion, FactoryTrial
from maq_api.db.session import Database
from maq_api.factory import evidence

from .test_migrations_roundtrip import POSTGRES_URL, postgres_guard, reset_postgres

V, DS = "d" * 64, "e" * 64
ARTIFACT: dict[str, Any] = {
    "verdict": "FAIL",
    "runs": [{"scenario": "profile_base", "slippage": 0.1,
              "out_of_sample": {"daily_sharpe": -0.12, "net": -12.5},
              "in_sample": {"series": {"daily": [["2024-01-02", 10000.0, 0.0], ["2024-01-03", 9999.99, -0.0]]}}}],
}  # fmt: skip
ARTIFACT_BYTES = json.dumps(ARTIFACT, indent=1, sort_keys=True).encode()
ARTIFACT_SHA = hashlib.sha256(ARTIFACT_BYTES).hexdigest()
PATH = ["result", "runs", 0, "in_sample", "series", "daily", 1, 2]
AUTH = "operator authorization 2026-11-25 v03.4.3 test"


def _seed(s: Any) -> None:
    s.add(FactoryStrategyVersion(id=V, strategy_id="SF-T", version_label="0.1", status="RESEARCH",
                                 engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M5", spec={}))  # fmt: skip
    s.add(FactoryDataset(id=DS, instrument="XAUUSD", timeframe="M5", source="test",
                         first_bar=func.now(), last_bar=func.now(), rows=1))  # fmt: skip
    s.flush()


@pytest.fixture
def db(make_client: Callable[..., TestClient]) -> Iterator[Database]:
    client = make_client()
    database: Database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as s:
        _seed(s)
        evidence.append_trial(s, version_id=V, dataset_id=DS, kind="evidence_indicators",
                              settings={"n": 1}, result={"ok": True}, verdict="PASS")  # fmt: skip
    yield database


def legacy_row(
    s: Any,
    artifact: dict[str, Any],
    *,
    stored_change: Callable[[dict[str, Any]], None] | None = None,
) -> FactoryTrial:
    """A row as the pre-v03.4.3 code wrote it to JSONB: hashed over the artifact (with -0.0), stored as
    JSONB gives it back (0.0). ``stored_change`` simulates a further, genuine difference."""
    last = s.scalars(select(FactoryTrial).order_by(FactoryTrial.id.desc()).limit(1)).first()
    prev = last.row_hash if last else None
    created = datetime.now(UTC)
    settings = {"trial_sha256": hashlib.sha256(json.dumps(artifact, indent=1, sort_keys=True).encode()).hexdigest(),
                "campaign": "c1", "candidate": 9}  # fmt: skip
    body = json.dumps({"prev": prev, "version": V, "dataset": DS, "kind": "backtest", "settings": settings, "result": artifact,
                       "verdict": "FAIL", "created_at": created.isoformat()}, sort_keys=True, separators=(",", ":"), default=str)  # fmt: skip
    stored = evidence.canonical(artifact)
    if stored_change:
        stored_change(stored)
    row = FactoryTrial(strategy_version_id=V, dataset_id=DS, kind="backtest", settings=settings, result=stored,
                       verdict="FAIL", created_at=created, prev_hash=prev, row_hash=hashlib.sha256(body.encode()).hexdigest())  # fmt: skip
    s.add(row)
    s.flush()
    return row


def attest(
    s: Any, row_id: int, artifact: bytes = ARTIFACT_BYTES, sha: str = ARTIFACT_SHA, auth: str = AUTH
) -> dict[str, Any]:
    return evidence.attest_signed_zero(
        s, row_id, artifact, artifact_sha256=sha, authorization=auth, operator="op"
    )


# --------------------------------------------------------------------------- canonical numbers
def test_canonical_numbers_follow_the_jsonb_round_trip() -> None:
    c = evidence.canonical({"nested": {"z": -0.0, "list": [-0.0, [0.0, -0.0]]}, "pos": 0.0, "int": 0, "neg": -1e-12,
                            "neg2": -0.125, "e16": 1e16, "neg_e16": -1.5e20, "e15": 1e15, "frac": 0.1 + 0.2, "big": 2**60,
                            "tuple": (1, -0.0), "flag": True, "none": None, "text": "-0.0"})  # fmt: skip
    assert math.copysign(1.0, c["nested"]["z"]) > 0 and all(
        math.copysign(1.0, v) > 0 for v in (c["nested"]["list"][0], c["nested"]["list"][1][1])
    )
    assert (
        c["pos"] == 0.0
        and isinstance(c["pos"], float)
        and c["int"] == 0
        and isinstance(c["int"], int)
    )
    assert c["neg"] == -1e-12 and c["neg2"] == -0.125  # small negative values keep their sign
    assert (
        c["e16"] == 10**16 and isinstance(c["e16"], int) and c["neg_e16"] == -150000000000000000000
    )
    assert (
        c["e15"] == 1e15
        and isinstance(c["e15"], float)
        and c["frac"] == 0.1 + 0.2
        and c["big"] == 2**60
    )
    assert (
        c["tuple"] == [1, 0.0] and c["flag"] is True and c["none"] is None and c["text"] == "-0.0"
    )
    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(evidence.EvidenceError, match="non-finite"):
            evidence.canonical({"x": [bad]})


def test_new_evidence_with_signed_zeros_and_large_floats_verifies(db: Database) -> None:
    with db.session() as s:
        evidence.append_trial(s, version_id=V, dataset_id=DS, kind="evidence_indicators", verdict="PASS",
                              settings={"a": -0.0}, result={"series": [[1, -0.0], {"b": -0.0}], "big": 1e16})  # fmt: skip
    with db.session() as s:
        assert evidence.verify_chain(s)["ok"] is True
        row = s.scalars(select(FactoryTrial).order_by(FactoryTrial.id.desc())).first()
        assert (
            row is not None
            and math.copysign(1.0, row.result["series"][0][1]) > 0
            and row.result["big"] == 10**16
        )


# --------------------------------------------------------------------------- the attestation
def test_a_row_specific_attestation_restores_verification_and_the_chain_continues(
    db: Database,
) -> None:
    with db.session() as s:
        row = legacy_row(s, ARTIFACT)
        row_id, row_hash = row.id, row.row_hash
    with db.session() as s:
        assert evidence.verify_chain(s) == {
            "rows": 2,
            "ok": False,
            "first_bad": row_id,
            "head": None,
        }
        n_before = len(evidence.prior_backtest_sharpes(s, "SF-T"))
        out = attest(s, row_id)
    assert out["corrections"] == [{"path": PATH, "original": "-0.0", "persisted": "0.0"}]
    assert out["chain_after"]["ok"] is True and out["chain_after"]["attested"] == [row_id]
    with db.session() as s:
        chain = evidence.verify_chain(s)
        assert chain["ok"] is True and chain["attested"] == [row_id] and chain["rows"] == 3
        att = s.get(FactoryTrial, out["attestation_row"])
        assert att is not None and att.kind == "chain_attestation" and att.verdict == "ATTESTED"
        assert att.prev_hash == row_hash  # linked to the original stored hash
        assert (
            att.settings["attested_row_hash"] == row_hash
            and att.settings["artifact_sha256"] == ARTIFACT_SHA
        )
        assert att.settings["authorization"] == AUTH
        original = s.get(FactoryTrial, row_id)
        assert original is not None and original.row_hash == row_hash  # never rewritten
        assert len(evidence.prior_backtest_sharpes(s, "SF-T")) == n_before  # no DSR count change
        nxt = evidence.append_trial(s, version_id=V, dataset_id=DS, kind="evidence_indicators",
                                    settings={"after": True}, result={"ok": True}, verdict="PASS")  # fmt: skip
        assert nxt.prev_hash == att.row_hash
    with db.session() as s:
        assert evidence.verify_chain(s)["ok"] is True and evidence.verify_chain(s)["rows"] == 4
        with pytest.raises(evidence.EvidenceError, match="already attested"):
            attest(s, row_id)


@pytest.mark.parametrize(("label", "kwargs", "change", "match"), [
    ("wrong artifact hash", {"sha": "0" * 64}, None, "not the official artifact"),
    ("another artifact", {"artifact": ARTIFACT_BYTES + b" "}, None, "not the official artifact"),
    ("missing authorization", {"auth": "ok"}, None, "authorization"),
    ("an extra genuine difference", {}, lambda r: r["runs"][0]["out_of_sample"].update(net=-99.0), "other than a signed zero"),
    ("multiple unexpected differences", {}, lambda r: (r.update(verdict="PASS"), r["runs"][0].update(slippage=0.3)), "2 difference"),
])  # fmt: skip
def test_invalid_attestations_are_refused_and_write_nothing(db: Database, label: str, kwargs: dict[str, Any],
                                                           change: Any, match: str) -> None:  # fmt: skip
    with db.session() as s:
        row_id = legacy_row(s, ARTIFACT, stored_change=change).id
    with db.session() as s, pytest.raises(evidence.EvidenceError, match=match):
        attest(s, row_id, **kwargs)
    with db.session() as s:
        assert not s.scalars(
            select(FactoryTrial).where(FactoryTrial.kind == "chain_attestation")
        ).all()
        assert evidence.verify_chain(s)["first_bad"] == row_id


def test_a_wrong_path_or_a_non_zero_correction_never_verifies(db: Database) -> None:
    with db.session() as s:
        row = legacy_row(s, ARTIFACT)
        good = {"attested_row": row.id, "attested_row_hash": row.row_hash, "attested_prev_hash": row.prev_hash,
                "method": evidence.ATTESTATION_METHOD,
                "corrections": [{"path": PATH, "original": "-0.0", "persisted": "0.0"}]}  # fmt: skip
        assert evidence.verify_chain(s, pending={row.id: good})["ok"] is True
        for corrections in ([{"path": [*PATH[:-1], 1], "original": "-0.0", "persisted": "0.0"}],   # wrong path
                            [{"path": ["result", "runs", 0, "out_of_sample", "net"], "original": "-12.5", "persisted": "0.0"}],
                            [{"path": PATH, "original": "1.0", "persisted": "0.0"}], []):  # fmt: skip
            assert (
                evidence.verify_chain(s, pending={row.id: {**good, "corrections": corrections}})[
                    "ok"
                ]
                is False
            )
        assert (
            evidence.verify_chain(s, pending={row.id: {**good, "attested_row_hash": "f" * 64}})[
                "ok"
            ]
            is False
        )
        # a forged attestation row appended to the chain does not make it verify
        evidence.append_trial(s, version_id=V, dataset_id=DS, kind="chain_attestation", verdict="ATTESTED",
                              settings={**good, "corrections": [{"path": [*PATH[:-1], 1], "original": "-0.0", "persisted": "0.0"}]},
                              result=None)  # fmt: skip
        assert evidence.verify_chain(s)["first_bad"] == row.id


def test_genuine_tampering_stays_detectable_after_an_attestation(db: Database) -> None:
    with db.session() as s:
        row_id = legacy_row(s, ARTIFACT).id
    with db.session() as s:
        attest(s, row_id)
    with db.session() as s:
        assert evidence.verify_chain(s)["ok"] is True
        row = s.get(FactoryTrial, row_id)
        assert row is not None
        # simulate an owner-level change of another value in the attested row (bypassing append-only)
        tampered = json.loads(json.dumps(row.result))
        tampered["runs"][0]["out_of_sample"]["net"] = 99.0
        s.expunge(row)
        row.result = tampered
        assert evidence._attestation_matches(row, s.scalars(select(FactoryTrial).where(
            FactoryTrial.kind == "chain_attestation")).one().settings) is False  # fmt: skip
        # and a second attestation row for the same target breaks the chain instead of overriding the first
        att = s.scalars(select(FactoryTrial).where(FactoryTrial.kind == "chain_attestation")).one()
        evidence.append_trial(s, version_id=V, dataset_id=DS, kind="chain_attestation", verdict="ATTESTED",
                              settings=dict(att.settings), result=None)  # fmt: skip
        assert evidence.verify_chain(s)["ok"] is False


def test_a_failure_during_the_recovery_rolls_everything_back(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.session() as s:
        row_id = legacy_row(s, ARTIFACT).id
    real = evidence.append_trial

    def append_then_fail(*args: Any, **kwargs: Any) -> Any:
        real(*args, **kwargs)
        raise RuntimeError("simulated failure after the append")

    monkeypatch.setattr(evidence, "append_trial", append_then_fail)
    with pytest.raises(RuntimeError), db.session() as s:
        attest(s, row_id)
    monkeypatch.undo()
    with db.session() as s:
        assert not s.scalars(
            select(FactoryTrial).where(FactoryTrial.kind == "chain_attestation")
        ).all()
        assert evidence.verify_chain(s)["first_bad"] == row_id


def test_the_first_failure_must_be_the_attested_row(db: Database) -> None:
    with db.session() as s:
        first = legacy_row(s, ARTIFACT).id
        legacy_row(s, ARTIFACT)  # a second broken row after it
    with db.session() as s:
        # the first row alone cannot be attested: the chain would still fail at the second
        with pytest.raises(evidence.EvidenceError, match="still fails"):
            attest(s, first)
        with pytest.raises(evidence.EvidenceError, match="first failure"):
            attest(s, first + 1)


def test_there_is_no_web_route_for_a_recovery(make_client: Callable[..., TestClient]) -> None:
    client = make_client()
    paths = [getattr(r, "path", "") for r in client.app.routes]
    assert not [p for p in paths if "attest" in p or "chain" in p]


# --------------------------------------------------------------------------- PostgreSQL round trip
@pytest.mark.skipif(not POSTGRES_URL, reason="set MAQ_TEST_POSTGRES_URL to run on PostgreSQL")
def test_postgres_round_trip_reproduces_the_production_case_and_the_fix() -> None:
    url = postgres_guard(POSTGRES_URL)
    reset_postgres(url)
    pg = Database(url)
    pg.upgrade()
    try:
        with pg.session() as s:
            _seed(s)
            evidence.append_trial(s, version_id=V, dataset_id=DS, kind="evidence_indicators", verdict="PASS",
                                  settings={"z": -0.0}, result={"series": [[1, -0.0]], "big": 1e16})  # fmt: skip
        with pg.session() as s:
            assert evidence.verify_chain(s)["ok"] is True  # v03.4.3: stored == hashed after JSONB
            # the pre-v03.4.3 path: hashed over -0.0 and stored raw; JSONB itself turns it into 0.0
            last = s.scalars(select(FactoryTrial).order_by(FactoryTrial.id.desc())).first()
            created = datetime.now(UTC)
            settings = {"trial_sha256": ARTIFACT_SHA}
            body = json.dumps({"prev": last.row_hash, "version": V, "dataset": DS, "kind": "backtest", "settings": settings,
                               "result": ARTIFACT, "verdict": "FAIL", "created_at": created.isoformat()},
                              sort_keys=True, separators=(",", ":"), default=str)  # fmt: skip
            s.add(FactoryTrial(strategy_version_id=V, dataset_id=DS, kind="backtest", settings=settings, result=ARTIFACT,
                               verdict="FAIL", created_at=created, prev_hash=last.row_hash,
                               row_hash=hashlib.sha256(body.encode()).hexdigest()))  # fmt: skip
        with pg.session() as s:
            broken = evidence.verify_chain(s)
            assert broken["ok"] is False
            row = s.get(FactoryTrial, broken["first_bad"])
            assert (
                row is not None
                and math.copysign(1.0, row.result["runs"][0]["in_sample"]["series"]["daily"][1][2])
                > 0
            )
            out = attest(s, row.id)
        with pg.session() as s:
            chain = evidence.verify_chain(s)
            assert (
                chain["ok"] is True
                and chain["attested"] == [row.id]
                and out["corrections"][0]["path"] == PATH
            )
    finally:
        pg.dispose()
        reset_postgres(url)

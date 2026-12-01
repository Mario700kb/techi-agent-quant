"""The complete evidence upload workflow through the API with REAL authorized evidence (lab-gated: MAQ_A4_REAL_EVIDENCE=1).

Package ire7-s01-todate-002 (1518756b), its sealed bundle a55f0b79 (26e13b9e) and the operator's original attempt-002
collection (6e0fdfd1), all already accepted (IRE-7). No backtest, no new evidence: the same records go through the
dashboard's upload routes with a session and a reauth, into a temporary store and database.
"""

from __future__ import annotations

import base64
import os
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.research import evidence, importer
from maq_api.research.importer import EvidenceStore
from tests.auth_support import PASSWORD, fresh_code

HOME = Path.home()
PACKAGE = HOME / "TECHI-Dev/lab/ire7/techi-package-ire7-s01-todate-002.zip"
BUNDLE = (
    HOME
    / "TECHI-Dev/lab/ire7/sealed/a55f0b794d89a3c915966738207af46d6a4dd2773d1169166367e91fb7ef1aab.zip"
)
COLLECTION = (
    HOME / "Downloads/TECHI-Dev/lab/ire7/attempt-002/techi-evidence-ire7-s01-todate-002.zip"
)
EVIDENCE_ID = "a55f0b794d89a3c915966738207af46d6a4dd2773d1169166367e91fb7ef1aab"
REPO = Path(__file__).resolve().parents[3]
API = "/api/v1/research"

pytestmark = pytest.mark.skipif(
    os.environ.get("MAQ_A4_REAL_EVIDENCE") != "1"
    or not all(p.is_file() for p in (PACKAGE, BUNDLE, COLLECTION)),
    reason="lab-gated: set MAQ_A4_REAL_EVIDENCE=1 on the dev build machine (real IRE-7 evidence files)",
)


def body(
    client: TestClient, path: Path | bytes, name: str, *, with_reauth: bool = True
) -> dict[str, Any]:
    data = path if isinstance(path, bytes) else path.read_bytes()
    out: dict[str, Any] = {"filename": name, "content_b64": base64.b64encode(data).decode()}
    if with_reauth:
        out |= {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]
    return out


def test_the_complete_upload_workflow_with_authorized_evidence(
    make_client: Any, tmp_path: Path
) -> None:
    assert evidence.sha256(PACKAGE.read_bytes()).startswith("1518756b")
    assert evidence.sha256(BUNDLE.read_bytes()).startswith("26e13b9e")
    assert evidence.sha256(COLLECTION.read_bytes()).startswith("6e0fdfd1")
    store_dir = tmp_path / "state" / "research-evidence"
    (tmp_path / "state").mkdir()
    client: TestClient = make_client(research_evidence_dir=store_dir,
                                     research_ex5_allowlist=REPO / "config/research/ex5_allowlist.json")  # fmt: skip
    anonymous = make_client(authenticated=False)
    assert (
        anonymous.post(
            f"{API}/evidence/import", json=body(client, BUNDLE, "b.zip", with_reauth=False)
        ).status_code
        == 401
    )
    no_reauth = client.post(
        f"{API}/evidence/import", json=body(client, BUNDLE, "b.zip", with_reauth=False)
    )
    assert no_reauth.status_code == 403 and no_reauth.json()["error"] == "reauth_required"

    registered = client.post(f"{API}/packages", json=body(client, PACKAGE, PACKAGE.name))
    assert (
        registered.status_code == 201 and registered.json()["package_id"] == "ire7-s01-todate-002"
    )
    imported = client.post(f"{API}/evidence/import", json=body(client, BUNDLE, BUNDLE.name))
    assert imported.status_code == 201, imported.text
    got = imported.json()
    assert got["evidence_id"] == EVIDENCE_ID and got["engineering_verdict"] == "PASS"
    assert (
        got["financial_verdict"] == "negative" and got["eligibility_status"] == "native_reference"
    )
    assert got["promotion_eligible"] is False and got["trades"] == 36
    again = client.post(f"{API}/evidence/import", json=body(client, BUNDLE, BUNDLE.name))
    assert again.status_code == 200 and again.json()["status"] == "unchanged"
    # the operator's original collection, sealed again against the stored package: the same evidence (same key)
    sealed = client.post(
        f"{API}/packages/ire7-s01-todate-002/seal", json=body(client, COLLECTION, COLLECTION.name)
    )
    assert sealed.status_code == 200, sealed.text
    assert sealed.json()["status"] == "unchanged" and sealed.json()["evidence_id"] == EVIDENCE_ID
    assert sealed.json()["seal"]["terminal_build"] == 6230
    # a tampered copy is refused and nothing is stored for it
    files = evidence._read_zip(BUNDLE.read_bytes())
    files["report.htm"] = files["report.htm"] + b" "
    out = BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    tampered = client.post(
        f"{API}/evidence/import", json=body(client, out.getvalue(), "tampered.zip")
    )
    assert tampered.status_code == 422 and tampered.json()["code"] == "tampered"
    # stored once, read-only, and verifiable after a restore
    stored = sorted(p.relative_to(store_dir).as_posix() for p in store_dir.rglob("*.zip"))
    assert stored == [f"bundles/26/{evidence.sha256(BUNDLE.read_bytes())}.zip",
                      f"packages/15/{evidence.sha256(PACKAGE.read_bytes())}.zip"]  # fmt: skip
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as s:
        assert importer.verify_store(s, EvidenceStore(store_dir)) == {
            "checked": 2,
            "ok": 2,
            "problems": [],
        }
    detail = client.get(f"{API}/evidence/{EVIDENCE_ID}").json()
    assert (
        detail["raw"]["storage_ref"].startswith("bundles/26/")
        and detail["attribution"]["account_id"] is None
    )

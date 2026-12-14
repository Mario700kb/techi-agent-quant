"""MCI: least-privilege service identities (no operator impersonation, no trading authority, independent audit)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api import cli
from maq_api.db.models import ConfigAuditEvent
from maq_api.research import factor_studies
from maq_api.services import config_versions as cv
from maq_api.services import service_identities as si

from .test_factor_study_service import _body, _datasets


def _db(client: TestClient) -> Any:
    return client.app.state.context.database.session()  # type: ignore[attr-defined]


def test_the_catalog_holds_no_trading_or_authentication_authority() -> None:
    assert si.PERMISSIONS and all(not any(w in p for w in si.FORBIDDEN_WORDS) for p in si.PERMISSIONS)
    for p in si.PERMISSIONS:
        assert p.startswith("research.")


def test_create_authenticate_authorize_and_disable_are_audited_without_an_operator(client: TestClient) -> None:
    with _db(client) as db:
        token = si.create(db, "research-admin", ["research.factor_study.create"], purpose="FS admin",
                          created_via="test")  # fmt: skip
        assert token.startswith(si.TOKEN_PREFIX) and token not in json.dumps(si.get(db, "research-admin"))
        ident = si.authenticate(db, token)
        si.authorize(db, ident, "research.factor_study.create")
        with pytest.raises(si.ServiceRefused):
            si.authorize(db, ident, "research.factor_study.start")
        with pytest.raises(si.ServiceRefused):
            si.authenticate(db, "techi-svc_wrong")
        with pytest.raises(si.ServiceRefused, match=r"forbidden_permission|never hold"):
            si.create(db, "trader-bot", ["research.factor_study.create"], purpose="x", created_via="test")
        with pytest.raises(cv.VersionError):
            si.create(db, "other", ["broker.order.submit"], purpose="x", created_via="test")
        si.disable(db, "research-admin", reason="test", via="test")
        with pytest.raises(si.ServiceRefused, match="disabled"):
            si.authenticate(db, token)
        rows = db.scalars(select(ConfigAuditEvent).where(ConfigAuditEvent.target_type == "service_identity")).all()
        actions = [r.action for r in rows]
        assert {"service.identity_created", "service.authorized", "service.refused",
                "service.identity_disabled"} <= set(actions)  # fmt: skip
        assert all(r.actor_operator_id is None and r.details["service_identity"] for r in rows)
        db.commit()


def test_a_service_identity_creates_and_starts_a_factor_study_without_any_operator(client: TestClient,
                                                                                    tmp_path: Path) -> None:  # fmt: skip
    a, b = _datasets(client)
    body = {k: v for k, v in _body(client, a, b).items() if k not in ("password", "code")}
    with _db(client) as db:
        token = si.create(db, "fs-admin", ["research.factor_study.create", "research.factor_study.start"],
                          purpose="FS", created_via="test")  # fmt: skip
        db.commit()
    tok = tmp_path / "tok"
    tok.write_text(token)
    tok.chmod(0o600)
    spec = tmp_path / "body.json"
    spec.write_text(json.dumps(body))
    settings = client.app.state.context.settings  # type: ignore[attr-defined]
    assert cli.main(["research-admin", "factor-study", "--token-file", str(tok), "--create", str(spec)]) == 0
    with _db(client) as db:
        assert factor_studies.studies(db) == []  # dry run rolled back
    assert cli.main(["research-admin", "factor-study", "--token-file", str(tok), "--create", str(spec),
                     "--execute"]) == 0  # fmt: skip
    with _db(client) as db:
        study = factor_studies.studies(db)[0]
        assert study["created_by_service"] == "fs-admin"
        assert cv.get_version(db, factor_studies.KIND, study["key"], 1).created_by is None
    assert cli.main(["research-admin", "factor-study", "--token-file", str(tok), "--start", study["key"],
                     "--execute"]) == 0  # fmt: skip
    assert cli.main(["research-admin", "factor-study", "--token-file", str(tok), "--cancel", study["key"],
                     "--execute"]) == 3  # no cancel permission: refused
    with _db(client) as db:
        assert factor_studies.latest(db, study["key"])[1]["started_by_service"] == "fs-admin"
    assert settings is not None
    tok.chmod(0o644)
    with pytest.raises(SystemExit):
        cli.main(["research-admin", "factor-study", "--token-file", str(tok), "--start", "fs-0001"])

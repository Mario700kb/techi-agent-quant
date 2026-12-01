"""Evidence storage integration: the hardened content-addressed store, verify-store, the upload size limit and the
reviewed compose overlay (synthetic data; no production resource)."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from maq_api.db.session import Database
from maq_api.research import evidence, importer
from maq_api.research.importer import EvidenceStore, ImportRefused

from .test_research_dashboard_api import allowlist, b64, reauth  # noqa: F401 (fixture)
from .test_research_windows_package import ALLOW, collection, package, seal

REPO = Path(__file__).resolve().parents[3]


class _ComposeLoader(yaml.SafeLoader):
    """Compose files use the ``!reset`` / ``!override`` tags."""


_ComposeLoader.add_constructor("!reset", lambda loader, node: None)
_ComposeLoader.add_constructor(
    "!override",
    lambda loader, node: (
        loader.construct_mapping(node)  # type: ignore[arg-type]
        if isinstance(node, yaml.MappingNode)
        else loader.construct_sequence(node)
    ),  # type: ignore[arg-type]
)


def compose(name: str) -> Any:
    return yaml.load((REPO / name).read_text(), Loader=_ComposeLoader)  # noqa: S506 - SafeLoader subclass


API = "/api/v1/research"


def refused(code: str, error: pytest.ExceptionInfo[ImportRefused]) -> None:
    assert error.value.code == code, str(error.value)


# ---------------------------------------------------------------------------- the store
def test_files_are_written_once_read_only_and_verified(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "store")
    ref = store.put("bundles", b"bundle bytes")
    path = tmp_path / "store" / ref
    assert stat.S_IMODE(path.stat().st_mode) == 0o440
    assert stat.S_IMODE((tmp_path / "store" / "bundles").stat().st_mode) == 0o750
    assert store.put("bundles", b"bundle bytes") == ref and store.get(ref) == b"bundle bytes"
    assert not [p for p in path.parent.iterdir() if p.name.endswith(".tmp")]


def test_a_tampered_or_missing_file_is_reported_never_served(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "store")
    ref = store.put("bundles", b"original")
    path = tmp_path / "store" / ref
    os.chmod(path, 0o600)
    path.write_bytes(b"changed")
    with pytest.raises(ImportRefused) as error:
        store.get(ref)
    refused("store_corrupt", error)
    with pytest.raises(ImportRefused) as error:
        store.put("bundles", b"original")  # an existing name with other bytes is never overwritten
    refused("store_corrupt", error)
    path.unlink()
    with pytest.raises(ImportRefused) as error:
        store.get(ref)
    refused("store_missing", error)


@pytest.mark.parametrize("where", ["root", "kind", "fan", "file"])
def test_symlinks_anywhere_in_the_store_are_refused(tmp_path: Path, where: str) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").write_bytes(b"not evidence")
    data = b"evidence"
    digest = evidence.sha256(data)
    root = tmp_path / "store"
    if where == "root":
        root.symlink_to(outside, target_is_directory=True)
    else:
        (root / "bundles").mkdir(parents=True)
        if where == "kind":
            (root / "bundles").rmdir()
            (root / "bundles").symlink_to(outside, target_is_directory=True)
        elif where == "fan":
            (root / "bundles" / digest[:2]).symlink_to(outside, target_is_directory=True)
        else:
            (root / "bundles" / digest[:2]).mkdir()
            (root / "bundles" / digest[:2] / f"{digest}.zip").symlink_to(outside / "secret")
    store = EvidenceStore(root)
    with pytest.raises(ImportRefused) as error:
        store.put("bundles", data)
    refused("store_unsafe", error)
    assert (outside / "secret").read_bytes() == b"not evidence"


def test_references_are_fixed_patterns_and_the_root_absolute(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "store")
    for ref in ("../etc/passwd", "bundles/aa/../../x.zip", "other/aa/" + "a" * 64 + ".zip", "/abs"):
        with pytest.raises(ImportRefused) as error:
            store.get(ref)
        refused("invalid_store_ref", error)
    with pytest.raises(ImportRefused) as error:
        store.put("../../escape", b"x")
    refused("invalid_store_kind", error)
    with pytest.raises(ImportRefused) as error:
        EvidenceStore(Path("relative/store"))
    refused("invalid_store_root", error)


def test_verify_store_checks_every_reference_after_a_restore(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{tmp_path / 'db.sqlite'}")
    database.upgrade()
    store = EvidenceStore(tmp_path / "store")
    pkg = package()
    with database.session() as s:
        importer.register_package(s, pkg, ex5_allowlist=ALLOW, store=store)
        importer.import_bundle(s, seal(collection(pkg), pkg)[0], store=store, ex5_allowlist=ALLOW)
    with database.session() as s:
        assert importer.verify_store(s, store) == {"checked": 2, "ok": 2, "problems": []}
    restored = EvidenceStore(tmp_path / "restored")  # a restore without the state snapshot
    with database.session() as s:
        report = importer.verify_store(s, restored)
    assert report["ok"] == 0 and {p["code"] for p in report["problems"]} == {"store_missing"}
    database.dispose()


# ---------------------------------------------------------------------------- upload limits
def test_oversized_uploads_are_refused_before_parsing(
    make_client: Any,
    tmp_path: Path,
    allowlist: Path,  # noqa: F811
) -> None:
    client: TestClient = make_client(
        research_evidence_dir=tmp_path / "store", research_ex5_allowlist=allowlist
    )
    from maq_api.routes import research

    huge = b"{" + b" " * (research.MAX_BODY + 1) + b"}"
    response = client.post(
        f"{API}/evidence/import", content=huge, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413 and response.json() == {"error": "upload_too_large"}
    assert (
        client.post(
            f"{API}/packages", content=huge, headers={"Content-Type": "application/json"}
        ).status_code
        == 413
    )
    # other routes are not limited by this middleware
    assert client.post(f"{API}/jobs", json={"spec": {"format": "x"}}).status_code == 422


# ---------------------------------------------------------------------------- the reviewed overlay
def test_the_research_overlay_only_sets_the_two_store_variables() -> None:
    overlay = compose("compose.onprem.research.yaml")
    assert set(overlay) == {"services"} and set(overlay["services"]) == {"api"}
    api = overlay["services"]["api"]
    assert set(api) == {
        "environment"
    }  # no volume, no host mount, no socket: the store lives in api_state
    assert api["environment"] == {
        "MAQ_RESEARCH_EVIDENCE_DIR": "/var/lib/techi/state/research-evidence",
        "MAQ_RESEARCH_EX5_ALLOWLIST": "/app/config/research/ex5_allowlist.json",
    }
    base = compose("compose.yaml")
    assert "api_state:/var/lib/techi/state" in base["services"]["api"]["volumes"]
    snapshot = compose("compose.onprem.yaml")["services"]["state-snapshot"]
    assert (
        "api_state:/var/lib/techi/state" in snapshot["volumes"]
    )  # the store is inside the backed-up state
    assert (
        REPO / "config/research/ex5_allowlist.json"
    ).is_file()  # shipped in the image (COPY config/)


def test_the_state_snapshot_backs_up_the_store_and_a_restore_verifies(tmp_path: Path) -> None:
    import tarfile

    from maq_api.state_snapshot import snapshot

    state = tmp_path / "state"
    state.mkdir()
    store = EvidenceStore(state / "research-evidence")
    ref = store.put("bundles", b"sealed bundle")
    out = tmp_path / "backup"
    out.mkdir(mode=0o700)
    result = snapshot(state, out)
    with tarfile.open(out / result["archive"]) as archive:
        names = archive.getnames()
        assert any(name.endswith(ref) for name in names)
        member = next(m for m in archive.getmembers() if m.name.endswith(ref))
        restored_root = tmp_path / "restored"
        (restored_root / "bundles" / ref.split("/")[1]).mkdir(parents=True)
        data = archive.extractfile(member).read()  # type: ignore[union-attr]
    (restored_root / ref).write_bytes(data)
    assert EvidenceStore(restored_root).get(ref) == b"sealed bundle"

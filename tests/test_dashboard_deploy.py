"""P1 component deployment (2026-12-21): the dashboard bundle and ``techi-deploy dashboard`` (no container is touched)."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import subprocess
import tarfile
from pathlib import Path
from typing import Any

import pytest
import yaml

from deploy.techi_ops import deploy
from tests.markers import posix_only
from tools.release import release

pytestmark = posix_only
ROOT = Path(__file__).resolve().parents[1]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _bundle(folder: Path, marker: str, *, commit: str = "a" * 40, **manifest: Any) -> tuple[Path, str]:
    """A bundle written by the release tool itself, from a synthetic build."""
    dist = folder / f"build-{marker}"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(f"<title>{marker}</title>")
    (dist / "assets" / f"index-{marker}.js").write_text(f"// {marker}")
    (dist / "sw.js").write_text("// worker")
    files = release.dashboard_files(dist)
    archive = folder / f"techi-dashboard-{marker}.tar"
    release.write_dashboard_archive(dist, files, archive)
    digest = _sha(archive.read_bytes())
    body = {"format": release.DASHBOARD_FORMAT, "commit": commit, "dirty": False, "archive": archive.name,
            "archive_sha256": digest, "files": files, **manifest}  # fmt: skip
    archive.with_suffix(".manifest.json").write_text(json.dumps(body))
    return archive, digest


@pytest.fixture
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "srv" / "dashboard"
    monkeypatch.setattr(deploy, "DASHBOARD_ROOT", root)
    monkeypatch.setattr(deploy, "OPS_STATE", tmp_path / "state")

    def forbidden(*args: Any, **_: Any) -> Any:
        raise AssertionError(f"techi-deploy dashboard ran a command: {args}")

    for name in ("run", "Popen", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    return root


def _deploy(bundle: tuple[Path, str] | None = None, *flags: str) -> tuple[int, list[str]]:
    lines: list[str] = []
    args = argparse.Namespace(bundle=str(bundle[0]) if bundle else None, sha256=bundle[1] if bundle else None,
                              manifest=None, rollback="--rollback" in flags, execute="--execute" in flags)  # fmt: skip
    return deploy.dashboard(args, lines.append), lines


def _served(root: Path) -> str:
    return (root / "dist" / "index.html").read_text()


def test_the_archive_is_reproducible_and_holds_only_dist(tmp_path: Path) -> None:
    (tmp_path / "1").mkdir()
    (tmp_path / "2").mkdir()
    one, two = _bundle(tmp_path / "1", "aa"), _bundle(tmp_path / "2", "aa")
    assert one[1] == two[1]
    with tarfile.open(one[0]) as tar:
        assert all(m.name.startswith("dist/") and m.isfile() and m.mtime == 0 for m in tar)


def test_a_dry_run_writes_nothing(site: Path, tmp_path: Path) -> None:
    code, lines = _deploy(_bundle(tmp_path, "aa"))
    assert code == 0 and all(line.startswith("DRY RUN") for line in lines) and not site.exists()


def test_deploy_switch_keep_the_previous_assets_and_roll_back(site: Path, tmp_path: Path) -> None:
    first, second = _bundle(tmp_path, "aa"), _bundle(tmp_path, "bb", commit="b" * 40)
    assert _deploy(first, "--execute")[0] == 0 and "aa" in _served(site)
    assert os.readlink(site / "dist") == f"releases/{first[1][:12]}"
    assert deploy.dashboard_seed_problem() is None  # the overlay may be added now
    assert _deploy(second, "--execute")[0] == 0 and "bb" in _served(site)
    assert (site / "dist" / "assets" / "index-aa.js").read_text() == "// aa"  # N-1: open tabs still load their chunks
    record = json.loads((tmp_path / "state" / "dashboard" / "current.json").read_text())
    assert record["commit"] == "b" * 40 and record["previous"] == first[1][:12] and record["containers_touched"] == []
    assert _deploy(None, "--rollback")[0] == 0 and "bb" in _served(site)  # dry run
    assert _deploy(None, "--rollback", "--execute")[0] == 0 and "aa" in _served(site)
    assert _deploy(second, "--execute")[0] == 0 and "bb" in _served(site)  # forward again: re-verified and reused


def test_a_wrong_sha256_or_a_manifest_of_another_build_is_refused(site: Path, tmp_path: Path) -> None:
    bundle, digest = _bundle(tmp_path, "aa")
    with pytest.raises(deploy.Refused, match="not the given"):
        _deploy((bundle, "0" * 64), "--execute")
    for change, match in (({"dirty": True}, "uncommitted"), ({"archive_sha256": "0" * 64}, "another bundle"),
                          ({"format": "x"}, "not a techi-dashboard-bundle"), ({"commit": "abc"}, "commit")):  # fmt: skip
        path = bundle.with_suffix(".manifest.json")
        good = path.read_text()
        path.write_text(json.dumps({**json.loads(good), **change}))
        with pytest.raises(deploy.Refused, match=match):
            _deploy((bundle, digest), "--execute")
        path.write_text(good)
    assert not site.exists()


@pytest.mark.parametrize("member", ["../escape.js", "dist/../../escape.js", "/etc/x", "dist/unlisted.js", "link"])
def test_an_unsafe_or_unlisted_member_is_refused_before_anything_is_written(
    site: Path, tmp_path: Path, member: str
) -> None:
    bundle, _ = _bundle(tmp_path, "aa")
    with tarfile.open(bundle, "a") as tar:
        info = tarfile.TarInfo("dist/evil.js" if member == "link" else member)
        if member == "link":
            info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
            tar.addfile(info)
        else:
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
    digest = _sha(bundle.read_bytes())
    path = bundle.with_suffix(".manifest.json")
    path.write_text(json.dumps({**json.loads(path.read_text()), "archive_sha256": digest}))
    with pytest.raises(deploy.Refused):
        _deploy((bundle, digest), "--execute")
    assert not site.exists() and not (tmp_path / "escape.js").exists()


def test_a_changed_release_directory_stops_a_rollback_and_the_overlay(site: Path, tmp_path: Path) -> None:
    first, second = _bundle(tmp_path, "aa"), _bundle(tmp_path, "bb")
    _deploy(first, "--execute")
    _deploy(second, "--execute")
    (site / "releases" / first[1][:12] / "index.html").write_text("changed by hand")
    with pytest.raises(deploy.Refused, match="does not match"):
        _deploy(None, "--rollback", "--execute")
    (site / "releases" / second[1][:12] / "index.html").write_text("changed by hand")
    assert "sha256 differs" in str(deploy.dashboard_seed_problem()) and os.readlink(site / "dist").endswith(second[1][:12])


def test_a_failed_record_undoes_the_switch(site: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _deploy(_bundle(tmp_path, "aa"), "--execute")

    def full(_record: dict[str, object]) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(deploy, "_write_records", full)
    with pytest.raises(deploy.Refused, match="undone"):
        _deploy(_bundle(tmp_path, "bb"), "--execute")
    assert "aa" in _served(site)


def test_the_overlay_waits_for_a_seeded_release_and_only_adds_the_read_only_mount(site: Path) -> None:
    assert "does not exist yet" in str(deploy.dashboard_seed_problem())
    api = yaml.safe_load((ROOT / deploy.DASHBOARD_OVERLAY).read_text())["services"]
    assert api == {"api": {"volumes": [{"type": "bind", "source": "/srv/techi/dashboard", "target": "/app/dashboard",
                                        "read_only": True, "bind": {"create_host_path": False}}]}}  # fmt: skip
    assert deploy.DASHBOARD_OVERLAY in deploy.REVIEWED_OVERLAYS and deploy.DASHBOARD_FORMAT == release.DASHBOARD_FORMAT


def test_a_run_cut_after_the_switch_needs_no_repair_by_hand(
    site: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second, third = _bundle(tmp_path, "aa"), _bundle(tmp_path, "bb"), _bundle(tmp_path, "cc")
    _deploy(first, "--execute")
    with monkeypatch.context() as cut:

        def killed(_record: dict[str, object]) -> Path:
            raise KeyboardInterrupt

        cut.setattr(deploy, "_write_records", killed)
        with pytest.raises(KeyboardInterrupt):
            _deploy(second, "--execute")
    assert "bb" in _served(site) and deploy.dashboard_seed_problem() is None
    assert _deploy(None, "--rollback", "--execute")[0] == 0 and "aa" in _served(site)
    assert _deploy(third, "--execute")[0] == 0 and "cc" in _served(site)
    assert not (tmp_path / "state" / "dashboard" / "intent.json").exists()


def test_an_unwritable_current_record_leaves_no_false_history(
    site: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _deploy(_bundle(tmp_path, "aa"), "--execute")
    records = tmp_path / "state" / "dashboard" / "records"
    before, write = sorted(records.iterdir()), deploy.write_release_record

    def full(directory: Path, record: dict[str, object], name: str | None = None) -> Path:
        if name == "current.json":
            raise OSError("disk full")
        return write(directory, record, name)

    monkeypatch.setattr(deploy, "write_release_record", full)
    with pytest.raises(deploy.Refused, match="undone"):
        _deploy(_bundle(tmp_path, "bb"), "--execute")
    assert "aa" in _served(site) and sorted(records.iterdir()) == before

"""P2-07: tools/release/state_docs.py generates the production-state section between markers and nothing else."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("state_docs", ROOT / "tools/release/state_docs.py")
assert spec and spec.loader
sd = importlib.util.module_from_spec(spec)
sys.modules["state_docs"] = sd
spec.loader.exec_module(sd)

SHA_A, SHA_W, SHA_S = "a" * 64, "b" * 64, "c" * 64


def record(release: str = "v03.12.9-rc1 (test)", **extra: Any) -> dict[str, Any]:
    return {
        "format": "techi-deployment-record/1",
        "release": release,
        "commits": ["abc1234 feat: one", "def5678 fix: two"],
        "images": {
            "api": f"sha256:{SHA_A} (techi-api:abc1234)",
            "worker": f"sha256:{SHA_W} (worker)",
            "sandbox": f"sha256:{SHA_S} (unchanged, engine 2901c506)",
        },
        "backups": ["techi-backup-20261208T220458Z (verified)"],
        "rollback": "api: techi-deploy apply with the v03.12.8-rc1 api digest f6a3b0e6; worker 688a02ad (tagged v03.12.8-rc1)",
        "verification": "locks True/False/False in api and worker",
        **extra,
    }


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "docs/evidence/deploy"
    folder.mkdir(parents=True)
    (folder / "V03128_RC1_DEPLOYMENT.json").write_text(
        json.dumps(record("v03.12.8-rc1", commits=["old0000 old"]))
    )
    (folder / "V03129_RC1_DEPLOYMENT.json").write_text(json.dumps(record()))
    (folder / "V03121_RC1_OPERATIONAL_UNBLOCKING.json").write_text(
        json.dumps(record("v09.9.9"))
    )  # not a deployment
    for name in sd.DOCS:
        (tmp_path / name).write_text(
            f"# Title of {name}\n\nIntro line kept.\n\n## 1. First section\n\nBody.\n"
        )
    return tmp_path


def read(repo: Path, name: str) -> str:
    return (repo / name).read_text()


def test_latest_record_by_release_not_by_file_order(repo: Path) -> None:
    (repo / "docs/evidence/deploy/V0394_DEPLOYMENT.json").write_text(
        json.dumps(record("v03.9.4-rc1 + rc2"))
    )
    path, data = sd.latest_record(repo)
    assert path.name == "V03129_RC1_DEPLOYMENT.json" and data["release"].startswith("v03.12.9-rc1")
    assert (
        sd.version_key("v03.12.9") > sd.version_key("v03.12.9-rc3") > sd.version_key("v03.9.9-rc1")
    )


def test_render_has_the_expected_facts(repo: Path) -> None:
    _, data = sd.latest_record(repo)
    text = sd.render(data, "V03129_RC1_DEPLOYMENT.json")
    assert text.startswith(sd.BEGIN) and text.endswith(sd.END)
    assert "api `aaaaaaaa`" in text and "worker `bbbbbbbb`" in text and "sandbox `cccccccc`" in text
    assert "engine `2901c506`" in text and "`abc1234 feat: one`" in text
    assert "techi-backup-20261208T220458Z" in text
    assert "previous release `v03.12.8-rc1` (api `f6a3b0e6`, worker `688a02ad`)" in text
    assert "`True/False/False`" in text
    assert SHA_A not in text  # short digests only


def test_missing_fields_are_stated_not_invented(repo: Path) -> None:
    text = sd.render({"release": "v03.7.0-rc1"}, "V0370_RC1_DEPLOYMENT.json")
    assert text.count(sd.NOT_RECORDED) >= 5 and "not stated in this record" in text


def test_init_inserts_markers_and_changes_nothing_else(repo: Path) -> None:
    before = {n: read(repo, n) for n in sd.DOCS}
    assert sd.main(["--init", "--write"], root=repo) == 0
    for name in sd.DOCS:
        text = read(repo, name)
        assert text.count(sd.BEGIN) == 1 and text.count(sd.END) == 1
        parts = sd.split(text)
        assert parts is not None
        assert text.replace(parts.section + "\n\n", "") == before[name]  # only the block was added
    assert sd.main(["--init", "--write"], root=repo) == 2  # never a second block


def test_write_replaces_only_the_block(repo: Path) -> None:
    sd.main(["--init", "--write"], root=repo)
    name = sd.DOCS[0]
    text = read(repo, name)
    stale = text.replace("api `aaaaaaaa`", "api `deadbeef`")
    edited = "HEAD before\n" + stale + "\ntail after, hand written\n"
    (repo / name).write_text(edited)
    assert sd.main(["--write", "--doc", name], root=repo) == 0
    fixed = read(repo, name)
    assert fixed == "HEAD before\n" + text + "\ntail after, hand written\n"
    assert (
        sd.main(["--check", "--doc", sd.DOCS[1]], root=repo) == 0
    )  # the other document is untouched


def test_dry_run_writes_nothing(repo: Path) -> None:
    before = {n: read(repo, n) for n in sd.DOCS}
    sd.main(["--init"], root=repo)
    assert {n: read(repo, n) for n in sd.DOCS} == before


def test_check_fails_when_stale_and_passes_when_current(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert sd.main(["--check"], root=repo) == 1  # no markers = stale
    sd.main(["--init", "--write"], root=repo)
    assert sd.main(["--check"], root=repo) == 0
    # a newer deployment record makes both documents stale
    (repo / "docs/evidence/deploy/V03130_RC1_DEPLOYMENT.json").write_text(
        json.dumps(record("v03.13.0-rc1"))
    )
    capsys.readouterr()
    assert sd.main(["--check"], root=repo) == 1
    out = capsys.readouterr().out
    assert all(f"{n}: STALE" in out for n in sd.DOCS) and "V03130_RC1_DEPLOYMENT.json" in out
    assert sd.main(["--write"], root=repo) == 0 and sd.main(["--check"], root=repo) == 0
    # a hand edit inside the markers is stale too
    name = sd.DOCS[1]
    (repo / name).write_text(read(repo, name).replace("Current production state", "Edited"))
    assert sd.main(["--check"], root=repo) == 1


def test_check_never_writes(repo: Path) -> None:
    sd.main(["--init", "--write"], root=repo)
    (repo / "docs/evidence/deploy/V03130_RC1_DEPLOYMENT.json").write_text(
        json.dumps(record("v03.13.0-rc1"))
    )
    before = {n: read(repo, n) for n in sd.DOCS}
    sd.main(["--check"], root=repo)
    assert {n: read(repo, n) for n in sd.DOCS} == before


@pytest.mark.parametrize(
    "broken",
    [
        sd.BEGIN + "\nx\n",  # no end
        sd.END + "\n" + sd.BEGIN + "\n",  # end before begin
        sd.BEGIN + "\n" + sd.END + "\n" + sd.BEGIN + "\n" + sd.END + "\n",  # twice
    ],
)
def test_broken_markers_are_refused_and_nothing_is_changed(repo: Path, broken: str) -> None:
    name = sd.DOCS[0]
    (repo / name).write_text("intro\n" + broken + "tail\n")
    assert sd.main(["--write", "--doc", name], root=repo) == 2
    assert read(repo, name) == "intro\n" + broken + "tail\n"


def test_write_without_markers_is_refused(repo: Path) -> None:
    before = read(repo, sd.DOCS[0])
    assert sd.main(["--write"], root=repo) == 2
    assert read(repo, sd.DOCS[0]) == before


def test_an_invalid_record_is_exit_2(repo: Path) -> None:
    (repo / "docs/evidence/deploy/V03140_RC1_DEPLOYMENT.json").write_text("{not json")
    assert sd.main(["--check"], root=repo) == 2


def test_repository_documents_are_current() -> None:
    """The committed documents must match the latest committed deployment record."""
    assert sd.main(["--check"]) == 0

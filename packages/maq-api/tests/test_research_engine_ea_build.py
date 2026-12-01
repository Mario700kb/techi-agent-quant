"""IRE-3: ea_build job in the isolated EA lab (fake container; the real lab run is gated on an x86-64 host)."""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from maq_api.research import ex5_allowlist, jobs
from research_engine import ea_build

ROOT = Path(__file__).resolve().parents[3]
EDITOR = b"MetaEditor64 synthetic binary"
TREE = {
    "Experts/TechiDemo.mq5": b"#include <TechiDemo/Core.mqh>\nint OnInit(){return(0);}\n",
    "Include/TechiDemo/Core.mqh": b"// core\n",
}


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    template = tmp_path / "template"
    terminal = template.joinpath(*ea_build.TERMINAL_DIR)
    (terminal / "MQL5" / "Include" / "Trade").mkdir(parents=True)
    (terminal / "MQL5" / "Experts").mkdir(parents=True)
    (terminal / "MQL5" / "Include" / "Trade" / "Trade.mqh").write_bytes(b"// stock library\n")
    (terminal / "MQL5" / "Include" / "TechiDemo").mkdir()
    (terminal / "MQL5" / "Include" / "TechiDemo" / "Stale.mqh").write_bytes(b"// stale lab copy\n")
    (terminal / "MetaEditor64.exe").write_bytes(EDITOR)
    monkeypatch.setattr(ea_build, "METAEDITOR_SHA256", ea_build.sha256(EDITOR))
    return template


@pytest.fixture
def store(tmp_path: Path) -> Path:
    (tmp_path / "store" / "ea_sources").mkdir(parents=True)
    path = tmp_path / "store" / "ea_sources" / f"{ea_build.tree_digest(TREE)}.zip"
    path.write_bytes(ea_build.pack_tree(TREE))
    return tmp_path / "store"


def job(tree: str | None = None, entry: str = "TechiDemo.mq5") -> jobs.EaBuildJob:
    spec = jobs.parse_spec({"format": "techi-research-job/1", "kind": "ea_build",
                            "source_tree": tree or ea_build.tree_digest(TREE), "entry": entry,
                            "metaeditor_build": 6328})  # fmt: skip
    assert isinstance(spec, jobs.EaBuildJob)
    return spec


class FakeLab:
    """Plays docker: image inspect, and the compile container writing what compile.sh writes."""

    def __init__(self, *, log: str = "Result: 0 errors, 0 warnings, 812 ms elapsed", rc: int = 1,
                 container_rc: int = 0, ex5: bool = True, image: str = ea_build.LAB_IMAGE) -> None:  # fmt: skip
        self.log, self.rc, self.container_rc, self.ex5, self.image = (
            log,
            rc,
            container_rc,
            ex5,
            image,
        )
        self.commands: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        args = list(args)
        self.commands.append(args)
        if args[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(args, 0, self.image + "\n", "")
        home = Path(args[args.index("-v") + 1].split(":")[0])
        mql5 = home.joinpath(*ea_build.TERMINAL_DIR, "MQL5")
        assert not (
            mql5 / "Include" / "TechiDemo" / "Stale.mqh"
        ).exists()  # template TECHI folders removed
        assert (mql5 / "Include" / "TechiDemo" / "Core.mqh").read_bytes() == TREE[
            "Include/TechiDemo/Core.mqh"
        ]
        if self.container_rc == 0:
            (home / "out" / "compile.rc").write_text(f"metaeditor rc={self.rc} (1 = success)\n")
            (home / "out" / "compile.log").write_text(self.log)
            if self.ex5:
                (mql5 / "Experts" / "TechiDemo.ex5").write_bytes(
                    b"EX5 compiled " + args[-1].encode()
                )
        return subprocess.CompletedProcess(
            args, self.container_rc, "", "Segmentation fault" * self.container_rc
        )


def test_a_build_runs_in_the_locked_down_lab_and_names_its_toolchain(
    lab: Path, store: Path
) -> None:
    fake = FakeLab()
    document = ea_build.build(job(), store, lab, run=fake)
    result = document["result"]
    assert result["status"] == "built" and result["errors"] == 0 and result["warnings"] == 0
    assert result["ex5"] == {"name": "TechiDemo.ex5", "sha256": ea_build.sha256(b"EX5 compiled Experts/TechiDemo.mq5"),
                             "bytes": 34}  # fmt: skip
    assert result["toolchain"]["image"] == ea_build.LAB_IMAGE and result["network"] == "none"
    assert result["toolchain"]["compile_script_sha256"] == ea_build.COMPILE_SCRIPT_SHA256
    assert document["result_sha256"] == ea_build.sha256(ea_build.canonical(result))
    command = fake.commands[-1]
    for flag in ("--network", "none", "--read-only", "--cap-drop", "ALL", "no-new-privileges", "10003:10003",
                 "linux/amd64", "--pids-limit"):  # fmt: skip
        assert flag in command
    assert any(arg.endswith(":/ro:ro") for arg in command) and command[-2:] == [
        "/ro/compile.sh",
        "Experts/TechiDemo.mq5",
    ]
    entry = ea_build.allowlist_entry(
        document, role="research", source_rev="test", recorded="2026-12-01"
    )
    assert (
        entry["ex5_sha256"] == result["ex5"]["sha256"]
        and entry["compiler"]["metaeditor_build"] == 6328
    )


@pytest.mark.parametrize(
    ("fake", "code"),
    [
        (FakeLab(container_rc=139), "lab_failed"),
        (FakeLab(log="", ex5=False, rc=139), "lab_failed"),
        (FakeLab(image="sha256:" + "0" * 64), "lab_mismatch"),
    ],
)
def test_a_broken_lab_is_never_a_build_result(
    lab: Path, store: Path, fake: FakeLab, code: str
) -> None:
    with pytest.raises(ea_build.BuildError) as error:
        ea_build.build(job(), store, lab, run=fake)
    assert error.value.code == code


def test_compiler_errors_or_warnings_fail_the_build(lab: Path, store: Path) -> None:
    result = ea_build.build(job(), store, lab, run=FakeLab(log="Result: 0 errors, 1 warnings"))[
        "result"
    ]
    assert result["status"] == "failed" and result["warnings"] == 1
    result = ea_build.build(
        job(), store, lab, run=FakeLab(log="Result: 2 errors, 0 warnings", ex5=False)
    )["result"]
    assert result["status"] == "failed" and result["ex5"] is None
    with pytest.raises(ea_build.BuildError, match="not_built"):
        ea_build.allowlist_entry({"result": result, "result_sha256": "x"}, role="research", source_rev="t",
                                 recorded="2026-12-01")  # fmt: skip


@pytest.mark.parametrize("name", ["accounts.dat", "common.ini"])
def test_a_template_with_account_state_is_refused(lab: Path, store: Path, name: str) -> None:
    (lab / "prefix" / "drive_c" / name).write_bytes(b"x")
    with pytest.raises(ea_build.BuildError) as error:
        ea_build.build(job(), store, lab, run=FakeLab())
    assert error.value.code == "lab_refused"


def test_a_template_with_price_history_or_another_editor_is_refused(lab: Path, store: Path) -> None:
    terminal = lab.joinpath(*ea_build.TERMINAL_DIR)
    (terminal / "bases").mkdir()
    with pytest.raises(ea_build.BuildError, match="lab_refused"):
        ea_build.check_template(lab)
    (terminal / "bases").rmdir()
    (terminal / "MetaEditor64.exe").write_bytes(b"another build")
    with pytest.raises(ea_build.BuildError, match="lab_mismatch"):
        ea_build.check_template(lab)


def test_the_job_binds_the_source_tree(lab: Path, store: Path) -> None:
    with pytest.raises(ea_build.BuildError, match="missing_input"):
        ea_build.build(job(tree="f" * 64), store, lab, run=FakeLab())
    other = {**TREE, "Include/TechiDemo/Core.mqh": b"// changed\n"}
    (store / "ea_sources" / f"{ea_build.tree_digest(TREE)}.zip").write_bytes(
        ea_build.pack_tree(other)
    )
    with pytest.raises(ea_build.BuildError, match="input_hash_mismatch"):
        ea_build.build(job(), store, lab, run=FakeLab())
    (store / "ea_sources" / f"{ea_build.tree_digest(other)}.zip").write_bytes(
        ea_build.pack_tree(other)
    )
    with pytest.raises(ea_build.BuildError, match="invalid_entry"):
        ea_build.build(
            job(tree=ea_build.tree_digest(other), entry="Missing.mq5"), store, lab, run=FakeLab()
        )


@pytest.mark.parametrize(
    "path",
    [
        "../Experts/X.mq5",
        "Experts/X.ex5",
        "Files/data.csv",
        "Libraries/evil.dll",
        "/abs/X.mq5",
        "Experts\\X.mq5",
    ],
)
def test_a_tree_holds_mql5_sources_only(path: str) -> None:
    with pytest.raises(ea_build.BuildError, match="invalid_source"):
        ea_build.tree_digest({path: b"x"})


def test_the_tree_digest_ignores_the_archive() -> None:
    assert ea_build.tree_digest(TREE) == ea_build.tree_digest(dict(reversed(list(TREE.items()))))
    assert ea_build.read_tree(ea_build.pack_tree(TREE)) == TREE


def test_the_recorded_lab_script_is_vendored_unchanged() -> None:
    assert ea_build.sha256(ea_build.COMPILE_SCRIPT.read_bytes()) == ea_build.COMPILE_SCRIPT_SHA256
    text = ea_build.COMPILE_SCRIPT.read_text()
    assert "MetaEditor64.exe /portable" in text and not re.search(
        r"curl|wget|terminal64|login", text
    )


def test_the_allowlist_separates_research_from_execution() -> None:
    path = ROOT / "config" / "research" / "ex5_allowlist.json"
    research = ex5_allowlist.hashes(path)
    assert "0193e58c64d47d39f76db03dd8a868168a70887ced799e99e8809a28938d8a9e" in research
    assert "11ad7e4da7ed468d2c13ff4be4c4d9ec02007594cf96b494b2ca576a5600bcaa" not in research
    assert (
        "11ad7e4da7ed468d2c13ff4be4c4d9ec02007594cf96b494b2ca576a5600bcaa"
        in ex5_allowlist.hashes(path, role="execution_reference")
    )


def test_a_duplicate_allowlist_entry_is_refused(tmp_path: Path) -> None:
    data: dict[str, Any] = json.loads(
        (ROOT / "config" / "research" / "ex5_allowlist.json").read_text()
    )
    data["entries"].append(data["entries"][0])
    (tmp_path / "a.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="twice"):
        ex5_allowlist.load(tmp_path / "a.json")


LAB = os.environ.get("TECHI_EA_LAB_TEMPLATE")


@pytest.mark.skipif(not LAB or platform.machine() not in ("x86_64", "AMD64"),
                    reason="needs the EA lab template and an x86-64 host (MetaEditor crashes under arm64 emulation)")  # fmt: skip
def test_the_lab_rebuilds_the_recorded_strategy_ea(
    tmp_path: Path,
) -> None:  # pragma: no cover - lab only
    template = Path(str(LAB))
    mql5 = template.joinpath(*ea_build.TERMINAL_DIR, "MQL5")
    tree = ea_build.source_tree_from_dir(mql5, ["Experts/TechiStrategyEA.mq5", "Include/TechiGold"])
    (tmp_path / "ea_sources").mkdir()
    (tmp_path / "ea_sources" / f"{ea_build.tree_digest(tree)}.zip").write_bytes(
        ea_build.pack_tree(tree)
    )
    result = ea_build.build(
        job(tree=ea_build.tree_digest(tree), entry="TechiStrategyEA.mq5"), tmp_path, template
    )["result"]
    # 0 errors / 0 warnings on the pinned toolchain; byte equality is not required (reproducibility NOT MET)
    # (docs/evidence/ire3/IRE3_LAB_REBUILD.json: 0629955b vs the recorded 11ad7e4d from the same source)
    assert result["status"] == "built" and result["errors"] == 0 and result["warnings"] == 0
    assert (
        result["source_tree"] == "4a6c2457111b2e05450be38bc00a48fe77fcaa1576e4c26df0da9cd744d56a83"
    )


def test_the_broker_leases_an_ea_build_job_and_records_the_build(
    lab: Path, store: Path, tmp_path: Path
) -> None:
    from maq_api.db.models import ResearchJob
    from maq_api.db.session import Database
    from research_engine import broker

    db = Database(f"sqlite:///{tmp_path / 'q.db'}")
    db.upgrade()
    with db.session() as s:
        built = jobs.submit(s, job().model_dump(mode="json"), operator_id=None).id
    lines: list[str] = []
    assert broker.run_next(db, store, "lab-1", image=None, execute_now=True, out=lines.append,
                           run=FakeLab(), lab_template=lab) == 0  # fmt: skip
    with db.session() as s:
        row = s.get(ResearchJob, built)
        assert row is not None and row.state == "succeeded" and row.result["status"] == "built"
        failing = jobs.submit(
            s, job(entry="Missing.mq5").model_dump(mode="json"), operator_id=None
        ).id
    assert broker.run_next(db, store, "lab-1", image=None, execute_now=True, out=lines.append,
                           run=FakeLab(), lab_template=lab) != 0  # fmt: skip
    with db.session() as s:
        row = s.get(ResearchJob, failing)
        assert row is not None and row.state == "failed" and "invalid_entry" in row.error
    db.dispose()

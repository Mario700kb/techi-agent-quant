"""AQ #15: the local CI equivalent never turns an incomplete run into a pass, and compares vulnerabilities one by one."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from tools.release import local_ci


def report(*found: tuple[str, str, str, str]) -> dict[str, Any]:
    return {"matches": [{"vulnerability": {"id": i, "severity": s}, "artifact": {"name": p, "version": v}} for i, p, v, s in found]}


def test_the_same_count_with_another_cve_is_a_new_finding(tmp_path: Path) -> None:
    old, new = report(("CVE-1", "a", "1", "High")), report(("CVE-2", "a", "1", "High"))
    diff = local_ci.cve_diff(old, new)
    assert diff["before"] == diff["after"] == {"High": 1}
    assert [r["id"] for r in diff["new"]] == ["CVE-2"] and [r["id"] for r in diff["fixed"]] == ["CVE-1"] and diff["new_severe"] == 1
    for name, content in (("old", old), ("new", new)):
        (tmp_path / name).write_text(json.dumps(content))
    args = ["cve-diff", "--before", str(tmp_path / "old"), "--after", str(tmp_path / "new")]
    assert local_ci.main(args) == 1
    assert local_ci.main([*args[:-1], str(tmp_path / "old")]) == 0
    assert local_ci.main([*args[:-1], str(tmp_path / "missing")]) == 2


@pytest.mark.parametrize("other", [{}, [], {"matches": None}, {"format": "something else"}])
def test_a_file_that_is_no_report_is_never_a_clean_result(tmp_path: Path, other: Any) -> None:
    (tmp_path / "old").write_text(json.dumps(report(("CVE-1", "a", "1", "High"))))
    (tmp_path / "new").write_text(json.dumps(other))
    assert local_ci.main(["cve-diff", "--before", str(tmp_path / "old"), "--after", str(tmp_path / "new")]) == 2


def test_the_highest_severity_counts_and_waived_findings_are_named() -> None:
    high, critical = report(("CVE-1", "a", "1", "High")), report(("CVE-1", "a", "1", "Critical"))
    assert local_ci.cve_diff(high, critical)["new_severe"] == 1 and local_ci.cve_diff(critical, high)["new_severe"] == 0
    two = report(("CVE-2", "b", "1", "High"), ("CVE-2", "b", "2", "Low"))
    assert local_ci.cve_diff(report(), two)["new"] == [{"id": "CVE-2", "package": "b", "severity": "High"}]
    assert local_ci.cve_diff(report(), {**report(), "ignoredMatches": report(("CVE-9", "c", "1", "High"))["matches"]})["ignored_by_waivers"] == {"before": [], "after": ["CVE-9 c"]}
    unnamed = {"matches": [{"vulnerability": {"id": "CVE-3", "severity": ""}, "artifact": {"name": "d"}}]}
    assert local_ci.cve_diff(report(), unnamed)["new"] == [{"id": "CVE-3", "package": "d", "severity": "Unknown"}]


def test_a_moved_version_is_not_new_and_a_raised_severity_is() -> None:
    old = report(("CVE-1", "a", "1", "High"), ("CVE-2", "b", "1", "Medium"))
    new = report(("CVE-1", "a", "2", "High"), ("CVE-2", "b", "1", "Critical"), ("CVE-3", "c", "1", "Low"))
    diff = local_ci.cve_diff(old, new)
    assert [(r["id"], r["severity"]) for r in diff["new"]] == [("CVE-2", "Critical"), ("CVE-3", "Low")]
    assert diff["new_severe"] == 1 and diff["fixed"] == []


GOOD = {"tests": 10, "failures": 0, "errors": 0, "skipped": 1}


@pytest.mark.parametrize(("codes", "sums", "total", "why", "ok"), [
    ([0, 0], GOOD, 10, {"needs Windows": 1}, True),
    ([0, 1], GOOD, 10, {}, False),  # a shard that ended badly, whatever its report says
    ([0, 0], GOOD, 11, {}, False),  # a collected test that never ran
    ([0, 0], {**GOOD, "errors": 1}, 10, {}, False),
    ([0, 0], GOOD, 10, {"set MAQ_TEST_POSTGRES_URL to test": 1}, False),  # the database this run exists for
    ([0, 0], GOOD, 10, {"x" * 150 + " MAQ_TEST_POSTGRES_URL": 1}, False),  # also when the name comes late in a long reason
    ([], dict.fromkeys(GOOD, 0), 0, {}, False),
])  # fmt: skip
def test_only_a_complete_backend_run_passes(codes: list[int], sums: dict[str, int], total: int, why: dict[str, int], ok: bool) -> None:
    assert local_ci.verdict(codes, sums, total, why) is ok


def test_every_file_is_in_exactly_one_shard() -> None:
    counts = Counter({"a": 50, "b": 30, "c": 20, "d": 5, local_ci.OWN_DATABASE: 9})
    parts = local_ci.split(counts, 2)
    assert parts == [["a", "d"], ["b", "c"]]
    assert len(local_ci.split(Counter({"a": 1}), 4)) == 1


def test_the_callers_environment_cannot_change_a_result(monkeypatch: pytest.MonkeyPatch) -> None:
    names = {"MAQ_API_SCALPING_PAPER", "TECHI_X", "VIRTUAL_ENV", "NVIDIA_API_KEY", "SOME_PASSWORD", "PYTEST_ADDOPTS", "GIT_DIR", "GIT_WORK_TREE",
             "PYTHONPATH", "PYTHONOPTIMIZE", "UV_PYTHON", "UV_PROJECT_ENVIRONMENT", "RUFF_CONFIG", "DATABASE_URL", "MT5_INTEGRATION"}  # fmt: skip
    for name in names:
        monkeypatch.setenv(name, "x")
    env = local_ci.clean_env()
    assert "PATH" in env and not names & env.keys() and env["TZ"] == "UTC"


def test_a_package_that_vanishes_during_the_run_is_noticed(tmp_path: Path) -> None:
    tree = tmp_path / "tree0"
    package = tree / ".venv/lib/python3.13/site-packages/numpy/random"
    package.mkdir(parents=True)
    for name in ("__init__.py", "_pickle.py", "_generator.so"):
        (package / name).write_text("")
    (package / "__pycache__").mkdir()
    (package / "__pycache__/x.pyc").write_text("")
    before = {tree: local_ci.installed(tree)}
    (package / "later.py").write_text("")
    assert local_ci.lost(before) == []
    (package / "__pycache__/x.pyc").unlink()  # a cache may go
    (package / "_generator.so").unlink()
    (found,) = local_ci.lost(before)
    assert found.startswith("tree0/") and found.endswith("numpy/random/_generator.so")


@pytest.mark.parametrize("inside", ["the temporary folder", "the repository"])
def test_the_record_may_not_lie_where_files_vanish_or_in_the_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, inside: str) -> None:
    monkeypatch.setattr(local_ci.tempfile, "gettempdir", lambda: str(tmp_path) if inside == "the temporary folder" else "/nowhere")
    out = (tmp_path if inside == "the temporary folder" else local_ci.ROOT) / "never-created"
    assert local_ci.main(["run", "--out", str(out), "--only", "lint"]) == 2 and not out.exists()


def test_an_inherited_git_dir_never_reaches_another_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one, two = tmp_path / "one", tmp_path / "two"
    for repo in (one, two):
        repo.mkdir()
        local_ci.sh(["git", "init", "-q", "-b", "main"], repo)
    monkeypatch.setenv("GIT_DIR", str(one / ".git"))
    assert Path(local_ci.sh(["git", "rev-parse", "--absolute-git-dir"], two)).resolve() == (two / ".git").resolve()


def test_an_unknown_step_is_refused_before_anything_runs(tmp_path: Path) -> None:
    assert local_ci.main(["run", "--out", str(tmp_path / "o"), "--only", "lint,nothing"]) == 2
    assert not (tmp_path / "o").exists()


def test_the_steps_are_the_commands_of_the_workflows() -> None:
    text = "".join((local_ci.ROOT / ".github/workflows" / f).read_text(encoding="utf-8") for f in ("ci.yml", "security.yml"))
    for command in ("ruff check", "mypy", "maq config validate", "tools/ci/check_ci_policy.py", "mt5_requirements.py --check", "npm run typecheck",
                    "npm test", "npm run build", "npm audit --audit-level=high"):  # fmt: skip
        assert command in text
        assert any(command in " ".join(c) for _, commands in local_ci.STATIC.values() for c in commands), command


def test_the_parallel_jobs_of_the_workflow_run_every_file_once(monkeypatch: pytest.MonkeyPatch) -> None:
    files = [f"tests/test_{n}.py" for n in range(9)] + [local_ci.OWN_DATABASE]
    monkeypatch.setattr(local_ci, "sh", lambda args, cwd: "\n".join(f"{f}::test_{k}" for n, f in enumerate(files) for k in range(n + 1)))
    parts = [local_ci.part(n, 4) for n in range(1, 6)]
    assert sorted(f for p in parts for f in p) == sorted(files) and parts[4] == [local_ci.OWN_DATABASE] and all(parts)
    for workflow, under in (("ci.yml", ""), ("security.yml", " --under packages/maq-api/tests")):
        text = (local_ci.ROOT / ".github/workflows" / workflow).read_text()
        assert "part: [1, 2, 3, 4, 5]" in text and f"part ${{{{ matrix.part }}}} --of 4{under} > part.txt" in text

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
    for name in ("MAQ_API_SCALPING_PAPER", "TECHI_X", "VIRTUAL_ENV", "NVIDIA_API_KEY", "SOME_PASSWORD", "PYTEST_ADDOPTS"):
        monkeypatch.setenv(name, "x")
    env = local_ci.clean_env()
    assert "PATH" in env and not {"MAQ_API_SCALPING_PAPER", "TECHI_X", "VIRTUAL_ENV", "NVIDIA_API_KEY", "SOME_PASSWORD", "PYTEST_ADDOPTS"} & env.keys()


def test_an_unknown_step_is_refused_before_anything_runs(tmp_path: Path) -> None:
    assert local_ci.main(["run", "--out", str(tmp_path / "o"), "--only", "lint,nothing"]) == 2
    assert not (tmp_path / "o").exists()


def test_the_steps_are_the_commands_of_the_workflows() -> None:
    text = "".join((local_ci.ROOT / ".github/workflows" / f).read_text(encoding="utf-8") for f in ("ci.yml", "security.yml"))
    for command in ("ruff check", "mypy", "maq config validate", "tools/ci/check_ci_policy.py", "mt5_requirements.py --check", "npm run typecheck",
                    "npm test", "npm run build", "npm audit --audit-level=high"):  # fmt: skip
        assert command in text
        assert any(command in " ".join(c) for _, commands in local_ci.STATIC.values() for c in commands), command

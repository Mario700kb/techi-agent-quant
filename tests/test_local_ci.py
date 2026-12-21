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


FILES = [f"tests/test_{n}.py" for n in range(40)]


@pytest.mark.parametrize(("of", "processes"), [(4, 4), (2, 4), (1, 1), (3, 2)])
def test_the_parallel_jobs_run_every_file_once(of: int, processes: int) -> None:
    counts = Counter({f: n + 1 for n, f in enumerate(FILES)} | {local_ci.OWN_DATABASE: 3})
    seconds = {f: float(n % 7) for n, f in enumerate(FILES[:30])}  # ten files nobody has measured
    jobs = local_ci.shares(counts, seconds, of, processes)
    assert len(jobs) == of and all(jobs) and sorted(f for job in jobs for files in job for f in files) == sorted(counts)
    assert [files for job in jobs for files in job if local_ci.OWN_DATABASE in files] == [[local_ci.OWN_DATABASE]]  # alone in its process
    assert jobs == local_ci.shares(Counter(dict(reversed(counts.items()))), seconds, of, processes)  # every job computes the same answer


def test_the_workflows_start_every_part_and_prove_that_nothing_is_missing() -> None:
    import yaml

    from tools.ci import ci_plan

    flows = {n: yaml.safe_load((local_ci.ROOT / f".github/workflows/{n}.yml").read_text()) for n in ("ci", "fast", "security")}
    for flow in flows.values():
        assert all(isinstance(job.get("timeout-minutes"), int) and job["timeout-minutes"] <= 40 for job in flow["jobs"].values())  # GitHub's own limit: 6 h
    for flow, job, proof, extra in (("ci", "test", "complete", ""), ("fast", "test", "complete", "--postgres"),
                                    ("security", "postgres", "postgres-complete", "--postgres --under packages/maq-api/tests")):  # fmt: skip
        jobs = flows[flow]["jobs"]
        runs = "\n".join(s.get("run", "") for s in jobs[job]["steps"])
        assert "local_ci.py shard ${{ matrix.part }} --of" in runs and not jobs[job]["strategy"]["fail-fast"]
        assert job in jobs[proof]["needs"] and "if" not in jobs[proof] and "if" not in jobs[job]
        assert f"local_ci.py complete reports {extra}".strip() in "\n".join(s.get("run", "") for s in jobs[proof]["steps"])
    postgres = flows["security"]["jobs"]["postgres"]
    assert postgres["strategy"]["matrix"]["part"] == [1, 2, 3, 4] and "--of 4 --under packages/maq-api/tests" in str(postgres["steps"])  # OD-48
    assert [m["part"] for m in ci_plan.matrix("3.13", 3)] == [1, 2, 3] and {m["of"] for m in ci_plan.matrix("3.13", 3)} == {3}
    assert flows["ci"][True].keys() == {"workflow_dispatch"} == flows["security"][True].keys() or flows["security"][True] is None
    assert flows["fast"]["concurrency"]["cancel-in-progress"] is True and "github.sha" in flows["ci"]["concurrency"]["group"]


def report_of(path: Path, cases: dict[str, int], inner: str = "", **sums: int) -> None:
    body = "".join(f'<testcase classname="{f}.TestX" file="where/it/was/written.py" name="t{k}" time="0.5">{inner}</testcase>' for f, n in cases.items() for k in range(n))
    sums = {"tests": sum(cases.values()), "failures": 0, "errors": 0, "skipped": 0, **sums}
    head = " ".join(f'{k}="{v}"' for k, v in sums.items())
    path.write_text(f"<testsuites><testsuite {head}>{body}</testsuite></testsuites>")


def test_only_every_test_once_is_complete(tmp_path: Path) -> None:
    counts = Counter({"a": 2, "b": 1})
    report_of(tmp_path / "1.xml", {"a": 2})
    assert local_ci.complete(tmp_path, counts, False)[0][0] == "b: 1 collected, 0 ran"  # a job that never reported
    report_of(tmp_path / "2.xml", {"b": 1})
    wrong, sums, seconds = local_ci.complete(tmp_path, counts, True)
    assert not wrong and sums["tests"] == 3 and seconds == {"a": 1.0, "b": 0.5}
    report_of(tmp_path / "3.xml", {"b": 1})
    assert local_ci.complete(tmp_path, counts, False)[0]  # twice
    report_of(tmp_path / "3.xml", {})
    report_of(tmp_path / "2.xml", {"b": 1}, failures=1)
    assert local_ci.complete(tmp_path, counts, False)[0]
    report_of(tmp_path / "2.xml", {"b": 1}, '<skipped message="set MAQ_TEST_POSTGRES_URL"/>', skipped=1)
    assert local_ci.complete(tmp_path, counts, True)[0] and not local_ci.complete(tmp_path, counts, False)[0]
    assert local_ci.complete(tmp_path / "none", Counter(), False)[0]


def test_a_test_that_stands_still_ends_its_job_and_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The hang of 2026-12-20 took hours because nothing ended it."""
    (tmp_path / "test_stands.py").write_text("import time\ndef test_stands_still():\n    time.sleep(60)\n")
    (tmp_path / "test_fine.py").write_text("def test_fine():\n    assert True\n")
    monkeypatch.setattr(local_ci, "ROOT", tmp_path)
    monkeypatch.setattr(local_ci, "STALL", 1)
    monkeypatch.delenv("MAQ_TEST_POSTGRES_URL", raising=False)
    assert local_ci.main(["shard", "1", "--of", "1", "--processes", "2", "--out", str(tmp_path / "out")]) == 1
    shown = capsys.readouterr().out
    assert "Timeout" in shown and "test_stands_still" in shown and "test_fine.py" in shown


def test_an_inherited_test_counts_where_it_ran(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real run: the broker contract is written in one file and runs in three (CI of 2026-12-20 called that incomplete)."""
    (tmp_path / "contract.py").write_text("class Contract:\n    def test_kept(self):\n        assert True\n")
    for n in ("a", "b"):
        (tmp_path / f"test_{n}.py").write_text(f"from contract import Contract\nclass Test{n.upper()}(Contract):\n    def test_own(self):\n        assert True\n")
    (tmp_path / "pytest.ini").write_text("[pytest]\npythonpath = .\n")
    monkeypatch.setattr(local_ci, "ROOT", tmp_path)
    monkeypatch.delenv("MAQ_TEST_POSTGRES_URL", raising=False)
    out = tmp_path / "out"
    assert local_ci.main(["shard", "1", "--of", "1", "--processes", "2", "--out", str(out)]) == 0
    assert local_ci.main(["complete", str(out), "--seconds", str(tmp_path / "s.json")]) == 0
    assert set(json.loads((tmp_path / "s.json").read_text())) == {"test_a.py", "test_b.py"}


# ---------------------------------------------------------------- what a routine commit needs
def plan_of(*files: str) -> list[str] | None:
    from tools.ci import ci_plan

    texts = {**dict.fromkeys(ci_plan.ALWAYS, ""), "packages/maq-api/tests/test_x.py": "from maq_api.services import tick_feed", "tests/test_other.py": "nothing"}
    return ci_plan.select(list(files), texts)[0]


def test_a_routine_commit_runs_what_names_it_and_the_guards() -> None:
    from tools.ci import ci_plan

    chosen = plan_of("packages/maq-api/src/maq_api/services/tick_feed.py")
    assert chosen is not None and "packages/maq-api/tests/test_x.py" in chosen and "tests/test_other.py" not in chosen
    assert set(ci_plan.ALWAYS) <= set(chosen) and plan_of("docs/A.md", "dashboard/src/A.tsx") == sorted(ci_plan.ALWAYS)
    assert all((local_ci.ROOT / f).is_file() for f in ci_plan.ALWAYS)
    assert "tests/test_other.py" in (plan_of("tests/test_other.py") or [])


def test_a_dashboard_test_runs_in_the_dashboard_job_not_the_whole_python_suite() -> None:
    """2026-12-21: dashboard/src/test/intradayStop.test.tsx selected every Python test ("no test names ...")."""
    from tools.ci import ci_plan

    for path in ("dashboard/src/test/intradayStop.test.tsx", "dashboard/src/test/setup.ts", "dashboard/e2e/smoke.spec.ts"):
        assert plan_of(path) == sorted(ci_plan.ALWAYS), path
        assert delivery_match(path, ci_plan.WEB)  # the dashboard job runs it
    # a Python test file and a Python support file keep the strict rule
    assert "tests/test_other.py" in (plan_of("dashboard/src/test/a.test.tsx", "tests/test_other.py") or [])
    assert plan_of("dashboard/src/test/a.test.tsx", "packages/maq-api/tests/some_support.py") is None
    assert plan_of("dashboard/src/test/a.test.tsx", "packages/maq-api/src/maq_api/services/nobody_names_me.py") is None


def delivery_match(path: str, patterns: tuple[str, ...]) -> bool:
    from tools.release import delivery

    return delivery.match(path, patterns)


@pytest.mark.parametrize("path", [
    "uv.lock", "packages/maq-api/pyproject.toml", "conftest.py", "packages/maq-api/tests/conftest.py", "tests/fakes/mt5.py", "tests/auth_support.py", "tests/factories.py", "config/risk_config.yaml",
    ".github/workflows/ci.yml", "packages/maq-api/src/maq_api/db/models.py", "packages/maq-core/src/maq_core/safety.py",
    "packages/maq-api/src/maq_api/services/nobody_names_me.py", "packages/maq-api/tests/some_support.py", "something/new.bin"])  # fmt: skip
def test_what_is_not_known_to_be_narrow_runs_everything(path: str) -> None:
    assert plan_of(path) is None and plan_of("docs/A.md", path) is None


def test_the_base_is_the_last_green_ancestor_and_the_old_python_comes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.ci import ci_plan

    runs = [{"head_sha": "other-branch", "created_at": "3"}, {"head_sha": "green", "created_at": "2"}, {"head_sha": "older", "created_at": "1"}]
    marks = [{"expired": False, "created_at": "2", "workflow_run": {"head_sha": "green"}}]
    answer: dict[str, Any] = {"runs": {"workflow_runs": runs}, "artifacts": {"artifacts": marks}}
    monkeypatch.setattr(ci_plan, "ask", lambda path: answer["runs" if "/runs?" in path else "artifacts"])
    moved = {"green": ["docs/A.md"], "older": [], "other-branch": None}
    monkeypatch.setattr(ci_plan, "changed", lambda base: moved[base])
    assert ci_plan.last_green() == "green" and ci_plan.python311("auto")[0] is False and ci_plan.python311("yes")[0] is True
    moved["green"] = ["uv.lock"]
    assert ci_plan.python311("auto")[0] is True
    marks[0]["expired"], moved["green"] = True, []
    assert ci_plan.python311("auto")[0] is True
    answer = {"runs": None, "artifacts": None}  # GitHub does not answer: everything runs
    assert ci_plan.last_green() is None and ci_plan.python311("auto")[0] is True and ci_plan.python311("no")[0] is False
    assert ci_plan.jobs_for(None, {}) == ci_plan.JOBS and ci_plan.jobs_for(["a"], {"a": 9.0}) == 1

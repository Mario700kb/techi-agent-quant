#!/usr/bin/env python3
"""The local CI equivalent (AQ #15, OD-29): one command for what .github/workflows/{ci,security}.yml check, with a record.

    python3 tools/release/local_ci.py run --commit HEAD --out DIR [--only lint,types,...] [--shards 4]
    uv run python tools/release/local_ci.py shard 1 --of 4 --out DIR [--under packages/maq-api/tests] [--files FILE] [--cov]
    uv run python tools/release/local_ci.py complete DIR [--under ...] [--files FILE] [--seconds FILE]
    python3 tools/release/local_ci.py cve-diff --before OLD.grype.json --after NEW.grype.json [--out FILE]

``run`` works on clean clones of exactly one commit, never on the working tree, and starts one disposable PostgreSQL container
(databases ``*_test``, loopback only). It passes only when every step passes AND the backend run executed every collected test, with
none skipped for a missing MAQ_TEST_POSTGRES_URL or driver. Only an allowlisted part of the caller's environment reaches any command.
It does not build or scan an image: ``release.py build / attest / verify`` do that. ``NOT_COVERED`` is part of every record.

``shard`` is one job of the workflows: its share of the test files in several pytest processes at once, each with a database of its own when
MAQ_TEST_POSTGRES_URL is set. A test that stands still for STALL seconds ends its process with the stack of every thread: without that limit
one lost cancellation held a whole run for hours (2026-12-20). ``complete`` is the proof over all jobs: every collected test ran exactly once.

``cve-diff`` compares Grype JSON reports finding by finding (id and package, at the highest severity reported). Exit 1 when a High or
Critical is new or a finding became High or Critical; exit 2 when a file is not a Grype report.

Standard library only. It is evidence for the operator, not a decision: OD-29 stays the operator's."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parents[2]
FORMAT: Final = "techi-local-ci/1"
POSTGRES: Final = "postgres:18.7-alpine@sha256:4239b4eefbca93fc6c8acc998198c6fdccfdf74d1c05f4aebf882998bdc01411"
#: seconds per test file, measured on GitHub (``complete --seconds`` writes a new one); a file that is not in it counts by its tests
SECONDS: Final = ROOT / "tools" / "ci" / "test_seconds.json"
STALL: Final = 300  # seconds one test may take
#: this file expects a database nobody else has written to
OWN_DATABASE: Final = "packages/maq-api/tests/test_r013_execution.py"
NOT_COVERED: Final = ("compose-secrets", "compose-linux", "edge-linux", "image-mt5", "image-caddy", "image-postgres-report",
                           "windows and macos matrix, Python 3.11", "coverage threshold", "python-deps (pip-audit)",
                           "gitleaks over the whole history (release.py attest scans the release range)",
                           "api image build and scan (release.py build)", "tests/test_dbroles.py against its own PostgreSQL container",
                           "ruff format --check (about 200 files predate it; style only)")
SEVERITY: Final = ("Unknown", "Negligible", "Low", "Medium", "High", "Critical")  # rising
SEVERE: Final = ("High", "Critical")
#: what a command may inherit: the tools themselves and the Docker connection, nothing that selects code, settings or a repository
KEEP: Final = re.compile(r"^(PATH|HOME|USER|LOGNAME|SHELL|TMPDIR|TERM|SSL_CERT_FILE|SSL_CERT_DIR|DOCKER_[A-Z_]+)$")

#: name -> (directory, commands). The same commands as the workflows.
STATIC: Final[dict[str, tuple[str, list[list[str]]]]] = {
    "lint": (".", [["uv", "run", "--no-sync", "ruff", "check", "."]]),
    "types": (".", [["uv", "run", "--no-sync", "mypy", "--platform", "linux"]]),
    "config": (".", [["uv", "run", "--no-sync", "maq", "config", "validate"]]),
    "policy": (".", [["uv", "run", "--no-sync", "python", "tools/ci/check_ci_policy.py", "."],
                     ["uv", "run", "--no-sync", "python", "tools/ci/grype_waivers.py", "security/grype-waivers.yaml", "--out", os.devnull],
                     ["uv", "run", "--no-sync", "python", "tools/release/mt5_requirements.py", "--check"]]),
    "dashboard": ("dashboard", [["npm", "ci", "--no-audit", "--no-fund"], ["npm", "run", "typecheck"], ["npm", "test"],
                                ["npm", "run", "build"], ["npm", "audit", "--audit-level=high"]]),
}  # fmt: skip
STEPS: Final = (*STATIC, "backend")


class CiError(RuntimeError):
    """The run could not be made. Never a pass."""


def clean_env() -> dict[str, str]:
    """No environment of the caller may change a result or name another repository: GIT_DIR, PYTHONPATH, UV_* and MAQ_* included."""
    return {**{k: v for k, v in os.environ.items() if KEEP.match(k)}, "TZ": "UTC", "LC_ALL": "en_US.UTF-8"}


def sh(args: list[str], cwd: Path | None = None) -> str:
    done = subprocess.run(args, cwd=cwd, env=clean_env(), capture_output=True, text=True, check=False)
    if done.returncode:
        raise CiError(f"{' '.join(args[:4])} failed ({done.returncode}): {done.stderr.strip()[-400:]}")
    return done.stdout.strip()


# ---------------------------------------------------------------- findings
def findings(report: Any) -> dict[tuple[str, str], str]:
    """(id, package) -> the highest severity reported for any of its versions. Anything but a Grype report is refused."""
    if not isinstance(report, dict) or not isinstance(report.get("matches"), list):
        raise CiError("not a Grype JSON report (no list of matches)")
    out: dict[tuple[str, str], str] = {}
    for match in report["matches"]:
        v, a = match.get("vulnerability") or {}, match.get("artifact") or {}
        key, severity = (str(v.get("id")), str(a.get("name"))), str(v.get("severity") or "Unknown")
        if rank(severity) > rank(out.get(key)):
            out[key] = severity
    return out


def ignored(report: dict[str, Any]) -> list[str]:
    """What a waiver hides: such a finding is missing from the comparison, so it is named beside it."""
    return sorted({f"{(m.get('vulnerability') or {}).get('id')} {(m.get('artifact') or {}).get('name')}" for m in report.get("ignoredMatches") or []})


def rank(severity: str | None) -> int:
    return SEVERITY.index(severity) if severity in SEVERITY else 0 if severity else -1


def cve_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """A version that moved but still has the finding is unchanged; a finding that rose to High or Critical is new."""
    old, new = findings(before), findings(after)

    def rows(keys: set[tuple[str, str]], src: dict[tuple[str, str], str]) -> list[dict[str, str]]:
        return [{"id": i, "package": p, "severity": src[(i, p)]} for i, p in sorted(keys)]

    def count(src: dict[tuple[str, str], str]) -> dict[str, int]:
        return dict(sorted(Counter(src.values()).items()))

    raised = {k for k in new.keys() & old.keys() if new[k] in SEVERE and rank(new[k]) > rank(old[k])}
    added = rows((new.keys() - old.keys()) | raised, new)
    return {"format": "techi-cve-diff/1", "before": count(old), "after": count(new), "new": added,
            "fixed": rows(old.keys() - new.keys(), old), "new_severe": sum(r["severity"] in SEVERE for r in added),
            "ignored_by_waivers": {"before": ignored(before), "after": ignored(after)}}  # fmt: skip


# ---------------------------------------------------------------- one run
def clone(commit: str, target: Path) -> None:
    """init + fetch: "git clone" of this repository can abort in Apple git 2.50."""
    target.mkdir()
    sh(["git", "init", "-q", "-b", "techi/development"], target)
    sh(["git", "fetch", "-q", "--no-tags", str(ROOT), commit], target)
    sh(["git", "reset", "-q", "--hard", "FETCH_HEAD"], target)
    if sh(["git", "rev-parse", "HEAD"], target) != commit or sh(["git", "status", "--porcelain"], target):
        raise CiError("the clone is not the clean commit")
    sh(["uv", "sync", "-q", "--locked", "--all-packages", "--extra", "postgres"], target)


def installed(tree: Path) -> set[str]:
    """Every installed file but Python's own caches. A test run may add files, never lose one."""
    return {str(p.relative_to(tree)) for p in (tree / ".venv").rglob("*") if p.is_file() and "__pycache__" not in p.parts}


def lost(before: dict[Path, set[str]]) -> list[str]:
    return sorted(f"{tree.name}/{f}" for tree, files in before.items() for f in files - installed(tree))


def static_step(name: str, tree: Path, out: Path) -> dict[str, Any]:
    folder, commands = STATIC[name]
    began, code = time.time(), 0
    with (out / f"{name}.log").open("w", encoding="utf-8") as log:
        for command in commands:
            log.write(f"$ {' '.join(command)}\n")
            log.flush()
            code = subprocess.run(command, cwd=tree / folder, env=clean_env(), stdout=log, stderr=subprocess.STDOUT, check=False).returncode
            if code:
                break
    return {"commands": [" ".join(c) for c in commands], "exit": code, "pass": code == 0, "seconds": round(time.time() - began)}


def collected(tree: Path) -> Counter[str]:
    text = sh([".venv/bin/python", "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"], tree)
    return Counter(line.split("::", 1)[0] for line in text.splitlines() if "::" in line)


def split(counts: Counter[str], shards: int) -> list[list[str]]:
    """Whole files, largest first into the smallest shard, so module fixtures stay together."""
    parts: list[tuple[int, list[str]]] = [(0, []) for _ in range(shards)]
    for file, n in sorted(counts.items(), key=lambda x: (-x[1], x[0])):
        if file == OWN_DATABASE:
            continue
        at = min(range(shards), key=lambda i: parts[i][0])
        parts[at] = (parts[at][0] + n, [*parts[at][1], file])
    return [sorted(files) for _, files in parts if files]


def tests_of(under: str = "", files: list[str] | None = None) -> Counter[str]:
    """The tests pytest collects, per file: all, those of one folder, or those of the named files."""
    chosen = files if files is not None else [under] if under else []
    text = sh([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *chosen], ROOT)
    return Counter(line.split("::", 1)[0] for line in text.splitlines() if "::" in line)


def weigh(counts: Counter[str], seconds: dict[str, float]) -> Counter[str]:
    """Milliseconds per file: as measured, else by its number of tests at the usual speed."""
    known = [f for f in counts if f in seconds]
    usual = sum(seconds[f] for f in known) / max(sum(counts[f] for f in known), 1) or 1.0
    return Counter({f: max(round(1000 * seconds.get(f, n * usual)), 1) for f, n in counts.items()})


def shares(counts: Counter[str], seconds: dict[str, float], of: int, processes: int) -> list[list[list[str]]]:
    """Per job the files of each of its processes. The file that needs an untouched database gets a process of its own in the last job."""
    bins = split(weigh(counts, seconds), of * processes)
    jobs = [bins[n::of] for n in range(of)]
    if OWN_DATABASE in counts:
        jobs[-1].append([OWN_DATABASE])
    return jobs


def database(url: str, name: str) -> str:
    """A new, empty database of this name beside the one of ``url``, and its address."""
    psycopg = importlib.import_module("psycopg")  # an extra: only a job with a database has it

    plain, _, _ = url.replace("+psycopg", "").rpartition("/")
    with psycopg.connect(url.replace("+psycopg", ""), autocommit=True) as db:
        db.execute(f'CREATE DATABASE "{name}"')
    return f"{plain.replace('postgresql:', 'postgresql+psycopg:')}/{name}"


def shard(number: int, of: int, processes: int, out: Path, under: str, files: list[str] | None, cov: bool) -> int:
    counts = tests_of(under, files)
    seconds = json.loads(SECONDS.read_text(encoding="utf-8")) if SECONDS.is_file() else {}
    mine = shares(counts, seconds, of, processes)[number - 1]
    if not mine:
        raise CiError("this job has no test file: fewer jobs are needed")
    out.mkdir(parents=True)
    url, began, running = os.environ.get("MAQ_TEST_POSTGRES_URL"), time.time(), []
    for n, chosen in enumerate(mine):
        name = f"p{number}-{n}"
        env = {**os.environ, "COVERAGE_FILE": str(out / f"{name}.coverage")}
        if url:
            env["MAQ_TEST_POSTGRES_URL"] = database(url, f"part{number}_{n}_test")
        command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-o", f"faulthandler_timeout={STALL}", "-o", "faulthandler_exit_on_timeout=true",
                   "-o", "junit_family=xunit1", f"--junitxml={out / name}.xml", *(["--cov", "--cov-report="] if cov else []), *chosen]  # fmt: skip
        log = (out / f"{name}.log").open("w", encoding="utf-8")
        running.append((name, log, subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)))
    codes = {}
    for name, log, process in running:
        codes[name] = process.wait()
        log.close()
    for name, code in codes.items():
        text = (out / f"{name}.log").read_text(encoding="utf-8", errors="replace")
        print(f"::group::{name}: exit {code}" if not code else f"FAILED {name}: exit {code}", text[-200_000:], "::endgroup::" if not code else "", sep="\n", flush=True)
    print(f"{len(codes)} processes, {round(time.time() - began)} s, exits {codes}")
    return 1 if any(codes.values()) else 0


def complete(folder: Path, counts: Counter[str], postgres: bool) -> tuple[list[str], dict[str, int], dict[str, float]]:
    """What is wrong with the reports of all jobs together (nothing, when every collected test ran exactly once and passed), the sums, seconds per file."""
    reports = sorted(folder.rglob("*.xml"))
    sums, why = totals(reports)
    ran, seconds = Counter[str](), Counter[str]()
    # the class name follows the node id; the "file" of an inherited test is where it was written, not where it ran
    modules = {file.removesuffix(".py").replace("/", "."): file for file in counts}
    for report in reports:
        for case in ET.parse(report).getroot().iter("testcase"):
            name = str(case.get("classname"))
            while name and name not in modules:
                name = name.rpartition(".")[0]
            file = modules.get(name) or f"unknown: {case.get('classname')}"
            ran[file] += 1
            seconds[file] += float(case.get("time") or 0)  # type: ignore[assignment]
    wrong = [f"{f}: {counts[f]} collected, {ran[f]} ran" for f in sorted(counts.keys() | ran.keys()) if counts[f] != ran[f]]
    if not counts or sums["failures"] or sums["errors"] or sums["tests"] != sum(counts.values()):
        wrong.append(f"collected {sum(counts.values())}, reported {sums}")
    if postgres:
        wrong += [f"skipped without PostgreSQL: {w[:120]}" for w in why if "POSTGRES_URL" in w or "psycopg" in w]
    return wrong, sums, {f: round(s, 1) for f, s in sorted(seconds.items())}


def totals(reports: list[Path]) -> tuple[dict[str, int], dict[str, int]]:
    sums, why = dict.fromkeys(("tests", "failures", "errors", "skipped"), 0), Counter[str]()
    for path in reports:
        tree = ET.parse(path).getroot()
        for suite in tree.iter("testsuite"):
            for key in sums:
                sums[key] += int(suite.get(key) or 0)
        why.update(s.get("message") or "" for s in tree.iter("skipped"))
    return sums, dict(why)


def verdict(codes: list[int], sums: dict[str, int], total: int, why: dict[str, int]) -> bool:
    needless = [w for w in why if "POSTGRES_URL" in w or "psycopg" in w]
    return bool(total) and not any(codes) and sums["tests"] == total and not sums["failures"] and not sums["errors"] and not needless


def backend(trees: list[Path], out: Path, image: str) -> dict[str, Any]:
    began, name = time.time(), f"techi-local-ci-{os.getpid()}"
    counts = collected(trees[0])
    parts = split(counts, len(trees))
    sh(["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=test", "-p", "127.0.0.1::5432", "--memory", "2g", image])
    try:
        for _ in range(120):  # -h: the server of the init phase listens on the socket only
            if not subprocess.run(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"], env=clean_env(), capture_output=True, check=False).returncode:
                break
            time.sleep(0.5)
        else:
            raise CiError("PostgreSQL did not become ready")
        port = sh(["docker", "port", name, "5432/tcp"]).splitlines()[0].rsplit(":", 1)[1]

        def start(tree: Path, label: str, files: list[str]) -> int:
            sh(["docker", "exec", name, "createdb", "-U", "postgres", f"{label}_test"])
            env = {**clean_env(), "MAQ_TEST_POSTGRES_URL": f"postgresql+psycopg://postgres:test@127.0.0.1:{port}/{label}_test"}
            with (out / f"{label}.log").open("w", encoding="utf-8") as log:
                return subprocess.run([".venv/bin/python", "-m", "pytest", *files, "-q", "-p", "no:cacheprovider", f"--junitxml={out}/{label}.xml"],
                                      cwd=tree, env=env, stdout=log, stderr=subprocess.STDOUT, check=False).returncode  # fmt: skip

        labels = [f"shard{n}" for n in range(len(parts))]
        with ThreadPoolExecutor(len(parts)) as pool:
            codes = list(pool.map(start, trees, labels, parts))
        if OWN_DATABASE in counts:
            labels.append("own")
            codes.append(start(trees[0], "own", [OWN_DATABASE]))
    finally:
        subprocess.run(["docker", "rm", "-f", name], env=clean_env(), capture_output=True, check=False)
    sums, why = totals([out / f"{label}.xml" for label in labels if (out / f"{label}.xml").is_file()])
    total = sum(counts.values())
    return {"commands": [f"pytest in {len(parts)} shards, one PostgreSQL database each ({image})"], "exit": max(codes, default=1),
            "collected": total, **sums, "passed": sums["tests"] - sums["failures"] - sums["errors"] - sums["skipped"],
            "skip_reasons": {w[:160]: n for w, n in why.items()}, "pass": verdict(codes, sums, total, why), "seconds": round(time.time() - began)}  # fmt: skip


def version_of(command: list[str]) -> str:
    try:
        return sh(command).splitlines()[0]
    except (CiError, OSError, IndexError):
        return "unavailable"


def run(args: argparse.Namespace) -> dict[str, Any]:
    commit = sh(["git", "rev-parse", "--verify", f"{args.commit}^{{commit}}"], ROOT)
    wanted = [s for s in args.only.split(",") if s] if args.only else list(STEPS)
    if unknown := set(wanted) - set(STEPS):
        raise CiError(f"unknown step(s): {', '.join(sorted(unknown))}; known: {', '.join(STEPS)}")
    out = Path(args.out).resolve()
    for place, why in ((Path(tempfile.gettempdir()).resolve(), "the system removes old files there"), (ROOT, "the clones would lie in the repository")):
        if out.is_relative_to(place):
            raise CiError(f"--out must not be inside {place}: {why}")
    out.mkdir(parents=True)  # a record is never overwritten
    tools = {n: version_of(c) for n, c in {"python": ["uv", "run", "--no-sync", "python", "-V"], "uv": ["uv", "--version"], "node": ["node", "--version"],
                                           "docker": ["docker", "--version"], "git": ["git", "--version"]}.items()}  # fmt: skip
    steps: dict[str, Any] = {}
    # beside the record, never in the system's temporary folder: macOS removes files older than three days from there every night at
    # 03:35, and installed packages carry the dates of their release (2026-12-19: a run lost numpy.random and others half-way)
    work = out / "work"
    work.mkdir()
    try:
        trees = [work / f"tree{n}" for n in range(args.shards if "backend" in wanted else 1)]
        with ThreadPoolExecutor(len(trees)) as pool:
            list(pool.map(lambda t: clone(commit, t), trees))
        before = {t: installed(t) for t in trees}
        static = [s for s in wanted if s in STATIC]
        with ThreadPoolExecutor(max(len(static), 1)) as pool:
            steps |= dict(zip(static, pool.map(lambda s: static_step(s, trees[0], out), static), strict=True))
        if "backend" in wanted:  # on its own: some tests measure time
            steps["backend"] = backend(trees, out, args.postgres_image)
        missing = lost(before)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if work.exists():
            print(f"local-ci: {work} could not be removed completely; it may be deleted", file=sys.stderr)
    record = {"format": FORMAT, "commit": commit, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "tools": tools, "steps": steps,
              "complete": set(wanted) == set(STEPS), "not_covered": list(NOT_COVERED),
              "environment_files_lost": len(missing), "lost_examples": missing[:5],
              "pass": bool(steps) and not missing and all(s["pass"] for s in steps.values())}  # fmt: skip
    (out / "local-ci.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", help="every check on clean clones of one commit")
    p.add_argument("--commit", default="HEAD")
    p.add_argument("--out", required=True, help="a new directory outside the repository and the temporary folder, for the logs and local-ci.json; "
                   "a killed run leaves its work folder there and a container techi-local-ci-<pid>: both may be deleted")
    p.add_argument("--only", help=f"some steps of {', '.join(STEPS)}; the record then says complete: false")
    p.add_argument("--shards", type=int, default=4)
    p.add_argument("--postgres-image", default=POSTGRES)
    p = sub.add_parser("shard", help="run the tests of one parallel CI job")
    p.add_argument("number", type=int)
    p.add_argument("--of", type=int, required=True)
    p.add_argument("--processes", type=int, default=4)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--cov", action="store_true")
    q = sub.add_parser("complete", help="prove over the reports of all jobs that every collected test ran once and passed")
    q.add_argument("folder", type=Path)
    q.add_argument("--postgres", action="store_true", help="no test may be skipped for a missing database")
    q.add_argument("--seconds", type=Path, help="write the measured seconds per file")
    for x in (p, q):
        x.add_argument("--under", default="")
        x.add_argument("--files", type=Path, help="a file that names the test files, one per line")
    p = sub.add_parser("cve-diff", help="compare two Grype JSON reports per finding")
    p.add_argument("--before", required=True)
    p.add_argument("--after", required=True)
    p.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            record = run(args)
            for name, step in record["steps"].items():
                extra = "".join(f" {k} {step[k]}" for k in ("collected", "passed", "failures", "errors", "skipped") if k in step)
                print(f"{'PASS' if step['pass'] else 'FAIL'} {name} {step['seconds']} s{extra}")
            if record["environment_files_lost"]:
                print(f"INVALID: {record['environment_files_lost']} installed files vanished during the run, e.g. {record['lost_examples'][0]}")
            print("PASS" if record["pass"] else "FAIL", record["commit"], "" if record["complete"] else "(not every step was asked for)")
            return 0 if record["pass"] else 1
        if args.command in ("shard", "complete"):
            files = args.files.read_text(encoding="utf-8").split() if args.files else None
            if files == []:
                raise CiError("no test file is named")
            if args.command == "shard":
                if not 1 <= args.number <= args.of or args.processes < 1:
                    raise CiError(f"the job must be 1 to {args.of}")
                return shard(args.number, args.of, args.processes, args.out.resolve(), args.under, files, args.cov)
            wrong, sums, seconds = complete(args.folder, tests_of(args.under, files), args.postgres)
            if args.seconds:
                args.seconds.write_text(json.dumps(seconds, indent=0) + "\n", encoding="utf-8")
            passed = sums["tests"] - sums["failures"] - sums["errors"] - sums["skipped"]
            print(*wrong, f"{'INCOMPLETE OR FAILED' if wrong else 'COMPLETE'}: {passed} passed, {sums['failures'] + sums['errors']} failed, {sums['skipped']} skipped", sep="\n")
            return 1 if wrong else 0
        diff = cve_diff(*(json.loads(Path(f).read_text(encoding="utf-8")) for f in (args.before, args.after)))
        text = json.dumps(diff, indent=1)
        if args.out:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(text)
        return 1 if diff["new_severe"] else 0
    except (CiError, OSError, ValueError) as error:
        print(f"local-ci: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

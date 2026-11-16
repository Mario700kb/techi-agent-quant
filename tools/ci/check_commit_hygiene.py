"""Pre-commit hygiene for deployment material (R5-F F1). Standard library only.

    python3 tools/ci/check_commit_hygiene.py [--staged]

Exit 1 when any check fails:

* **ignored files in kit paths** — a file under ``deploy/``, ``tools/release/``, ``tests/edge/``
  or ``compose.linode.yaml`` that ``.gitignore`` hides (caches excluded). R5-E committed the kit
  without its env template because ``git ls-files --others --exclude-standard`` never lists
  ignored files; ``git status --ignored`` does.
* with ``--staged``: **artifacts** among the staged files (databases, archives, dumps, age
  files, keys, caches) and **globally routable IPv4 literals** in staged added lines (the
  repository is public; RFC 1918 / RFC 5737 / loopback / link-local are fine). Addresses are
  counted, never printed.
"""

from __future__ import annotations

import ipaddress
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KIT_PATHS = ("deploy/", "tools/release/", "tests/edge/", "compose.linode.yaml")
CACHE = re.compile(r"(^|/)(__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache)(/|$)|\.pyc$")
ARTIFACT = re.compile(r"\.(db|db-wal|db-shm|sqlite3?|tar|tar\.gz|tgz|dump|age|pem|key|p12)$|"
                      r"(^|/)(\.env$|secrets/|backups?/)", re.I)  # fmt: skip
IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")


def git(*args: str) -> str:
    # fixed `git` subcommands with arguments built here, argv list, shell=False
    command = ["git", "-C", str(ROOT), *args]
    result = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603
    return result.stdout


def ignored_kit_files() -> list[str]:
    out = []
    for line in git("status", "--porcelain", "--ignored", "--untracked-files=all").splitlines():
        if not line.startswith("!! "):
            continue
        path = line[3:]
        if path.startswith(KIT_PATHS) and not CACHE.search(path):
            out.append(path)
    return out


def global_ipv4(text: str) -> int:
    count = 0
    for match in IPV4.finditer(text):
        try:
            if ipaddress.ip_address(match.group(1)).is_global:
                count += 1
        except ValueError:
            continue
    return count


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    problems: list[str] = []
    for path in ignored_kit_files():
        problems.append(f"{path}: ignored by .gitignore but part of the deployment kit")
    if "--staged" in args:
        for path in git("diff", "--cached", "--name-only").splitlines():
            if ARTIFACT.search(path) or CACHE.search(path):
                problems.append(f"{path}: looks like an artifact (database/archive/key/cache)")
        added = "\n".join(line[1:] for line in git("diff", "--cached", "-U0").splitlines()
                          if line.startswith("+") and not line.startswith("+++"))  # fmt: skip
        found = global_ipv4(added)
        if found:
            problems.append(f"{found} globally routable IPv4 literal(s) in staged lines")
    for problem in problems:
        print(f"commit hygiene: {problem}", file=sys.stderr)
    print(f"commit hygiene: {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())

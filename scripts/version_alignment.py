"""Fingerprint this checkout so the Mac and the Windows test machine can be compared.

Prints (and with ``--out`` saves) what decides behaviour: git commit and branch,
uncommitted changes, the lock files, the workspace package versions, the
effective config (hashed, after MAQ_* overrides) and the execution lock. Then,
on the other machine, ``--compare that-file.json`` lists every difference.

Secrets are never included: environment variables are reported only as
"set" / "not set", and config values only as hashes.

    uv run python scripts/version_alignment.py --out reports/alignment-mac.json
    # copy the file to Windows, then:
    uv run python scripts/version_alignment.py --compare reports/alignment-mac.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path
from typing import Any

repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

PACKAGES = ["maq-core", "maq-cli", "maq-brokers", "maq-risk", "maq-engine", "maq-mt5-gateway", "maq-api",
            "fastapi", "pydantic", "sqlalchemy", "alembic", "openai", "numpy", "MetaTrader5"]  # fmt: skip
ENV_VARS = ["NVIDIA_API_KEY", "MAQ_GATEWAY_TOKEN", "MAQ_GATEWAY_URL", "MAQ_API_DATABASE_URL",
            "MAQ_KILL_SWITCH_FILE", "MAQ_HOME", "MAQ_TOOL__MT5__TERMINAL_PATH"]  # fmt: skip
# Differences that are expected between machines and are reported, not flagged.
MACHINE_SPECIFIC = {"platform", "python", "env", "packages.MetaTrader5", "config.tool"}


def git(*args: str) -> str | None:
    executable = shutil.which("git")
    if executable is None:
        return None
    try:
        # Fixed argv, no shell: read-only git metadata.
        out = subprocess.run(  # noqa: S603
            [executable, *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    # Normalise line endings so a CRLF checkout on Windows hashes like LF on the Mac.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]


def fingerprint() -> dict[str, Any]:
    from maq_core import safety
    from maq_core.config import ConfigError, load_config

    status = git("status", "--porcelain")
    try:
        config = load_config(repo_root / "config").model_dump(mode="json")
        config_hashes = {
            section: hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:16]
            for section, values in config.items()
        }
    except ConfigError as error:
        config_hashes = {"error": f"{len(error.issues)} problem(s)"}
    packages = {}
    for name in PACKAGES:
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            packages[name] = None
    return {
        "git": {
            "commit": git("rev-parse", "HEAD"),
            "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
            "uncommitted_files": len(status.splitlines()) if status else 0,
        },
        "locks": {
            "uv.lock": sha256(repo_root / "uv.lock"),
            "dashboard/package-lock.json": sha256(repo_root / "dashboard" / "package-lock.json"),
        },
        "packages": packages,
        "config": config_hashes,
        "execution": {"phase": safety.PHASE, "broker_writes_locked": safety.BROKER_WRITES_LOCKED},
        "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
        "python": platform.python_version(),
        "env": {name: ("set" if os.environ.get(name) else "not set") for name in ENV_VARS},
    }


def flatten(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in data.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(flatten(value, f"{name}."))
        else:
            out[name] = value
    return out


def compare(mine: dict[str, Any], theirs: dict[str, Any]) -> int:
    a, b = flatten(mine), flatten(theirs)
    problems = 0
    for key in sorted(set(a) | set(b)):
        if a.get(key) == b.get(key):
            continue
        expected = any(key == m or key.startswith(f"{m}.") for m in MACHINE_SPECIFIC)
        marker = "  (machine-specific)" if expected else ""
        problems += 0 if expected else 1
        print(f"{'~' if expected else '!'} {key}: here={a.get(key)!r} other={b.get(key)!r}{marker}")
    if mine["git"]["uncommitted_files"] or theirs["git"]["uncommitted_files"]:
        print("! uncommitted changes exist on one side: commit or stash them before comparing")
        problems += 1
    print("ALIGNED" if problems == 0 else f"{problems} difference(s) to resolve")
    return 0 if problems == 0 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, help="write the fingerprint to this JSON file")
    parser.add_argument(
        "--compare", type=Path, help="compare with a fingerprint from the other machine"
    )
    args = parser.parse_args(argv)
    data = fingerprint()
    print(json.dumps(data, indent=2))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    if args.compare:
        print()
        return compare(data, json.loads(args.compare.read_text(encoding="utf-8")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

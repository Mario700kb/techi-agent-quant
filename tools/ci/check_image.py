"""Image policy for the api image (T-IMG-02, T-IMG-03, T-SEC-C01 at image level).

    python tools/ci/check_image.py IMAGE

* ``Config.User`` is ``10001:10001`` (non-root).
* No environment variable in the image config carries a secret-looking value.
* Inside a ``--read-only --network none`` container: writes fail everywhere except ``/tmp``
  and the state volume; no file matches ``*.db``, ``.env*``, ``*credentials*``, ``auth.json``,
  ``kek_v*``; no ``.git`` directory and no ``node_modules``; the api imports, and
  ``BROKER_WRITES_LOCKED`` is ``True``.

Exit 1 on any violation. Local Docker only; nothing is pushed.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys

SECRET_NAME = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|PRIVATE|CREDENTIAL|_KEK$)", re.I)
PROBE = r"""
import fnmatch, json, os, sys
bad = []
patterns = ["*.db", "*.db-*", ".env", ".env.*", "*credentials*", "auth.json", "kek_v*", "*.pem"]
for root, dirs, files in os.walk("/", topdown=True):
    if root.startswith(("/proc", "/sys", "/dev")):
        dirs[:] = []
        continue
    for d in list(dirs):
        if d in (".git", "node_modules") and not root.startswith("/usr/lib"):
            bad.append(os.path.join(root, d))
    for f in files:
        if root.startswith(("/etc/ssl", "/usr/share/ca-certificates")) or (
            root.startswith(("/opt/venv", "/usr")) and f.endswith((".pem", ".py", ".pyc"))
        ):
            continue  # public CA bundles and library source (e.g. a module named credentials.py)
        if any(fnmatch.fnmatch(f, p) for p in patterns):
            bad.append(os.path.join(root, f))
writable = []
for path in ("/", "/app", "/app/config", "/opt/venv", "/etc", "/var/lib/techi"):
    try:
        with open(os.path.join(path, ".write-probe"), "w") as handle:
            handle.write("x")
        writable.append(path)
    except OSError:
        pass
for path in ("/tmp", "/var/lib/techi/state"):
    with open(os.path.join(path, ".write-probe"), "w") as handle:
        handle.write("x")
os.makedirs("/var/lib/techi/state/logs", exist_ok=True)
import maq_api.app  # noqa: F401
from maq_core.safety import BROKER_WRITES_LOCKED
print(json.dumps({"bad": bad, "writable": writable, "uid": os.getuid(), "locked": BROKER_WRITES_LOCKED}))
"""


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: check_image.py IMAGE", file=sys.stderr)
        return 2
    image = args[0]
    docker = shutil.which("docker")
    if docker is None:
        print("docker is not available", file=sys.stderr)
        return 2
    errors: list[str] = []
    info = json.loads(subprocess.run([docker, "image", "inspect", image], capture_output=True,  # noqa: S603
                                     text=True, check=True).stdout)[0]  # fmt: skip
    config = info["Config"]
    if config.get("User") != "10001:10001":
        errors.append(f"image user is {config.get('User')!r}, expected 10001:10001")
    for entry in config.get("Env") or []:
        name, _, value = entry.partition("=")
        if SECRET_NAME.search(name) and value:
            errors.append(f"image env {name} carries a value")
    run = subprocess.run(  # noqa: S603 - fixed argv
        [docker, "run", "--rm", "--read-only", "--network", "none", "--cap-drop", "ALL",
         "--security-opt", "no-new-privileges", "--tmpfs", "/tmp",  # noqa: S108 - mount arg
         "--tmpfs", "/var/lib/techi/state:uid=10001,gid=10001,mode=0700",
         "--entrypoint", "python", image, "-c", PROBE],
        capture_output=True, text=True, check=False, timeout=300,
    )  # fmt: skip
    if run.returncode != 0:
        errors.append(f"probe container failed: {run.stderr[-800:]}")
    else:
        report = json.loads(run.stdout.strip().splitlines()[-1])
        if report["bad"]:
            errors.append(f"forbidden files in the image: {report['bad'][:20]}")
        if report["writable"]:
            errors.append(f"writable outside /tmp and the state volume: {report['writable']}")
        if report["uid"] != 10001:
            errors.append(f"runs as uid {report['uid']}")
        if report["locked"] is not True:
            errors.append("BROKER_WRITES_LOCKED is not True")
    for error in errors:
        print(error, file=sys.stderr)
    print(f"image policy {image}: {len(errors)} violation(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

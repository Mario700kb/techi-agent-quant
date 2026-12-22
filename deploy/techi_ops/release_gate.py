"""``techi-release`` / ``techi-release-approve``: a deployment by an agent needs the operator's approval (AQ #9, OD-05).

    techi-release request api --label v0332 --commit <40 hex> --api-image sha256:<64 hex> [--archive api.tar.gz] [--migrate]
    techi-release request dashboard --commit <40 hex> --bundle techi-dashboard-<commit12>.tar --manifest <file>
    techi-release status
    techi-release run <id>
    techi-release-approve <id>          # the operator, at a terminal

Host tool, standard library only, run through sudo. Two entry points, so the sudo rule of the release account names ONE
command and that command cannot approve:

* ``request`` copies the files into a root-only store, records their sha256 and the plan (dry run) of ``techi-deploy``.
  Nothing is loaded, installed or restarted. The id is the start of the sha256 of the request.
* ``techi-release-approve`` shows exactly that request and asks the operator to type its id. It refuses every account
  that is not in ``approvers`` of the root-owned configuration. The approval names the sha256 of the request.
* ``run`` executes the approved request once, within ``APPROVAL_MINUTES``, with fixed arguments of ``techi-deploy``,
  after it hashed the stored files again. The approval is used up before the first step, also when a step fails.

``techi-release`` works in a system unit of its own (``systemd-run``): the account that called it owns its session, so it
could otherwise kill, freeze or limit the root processes in the middle of an approved deployment (security review
2026-12-22).

Not possible through the gate, on purpose: settings (``--set``), overlays, host tools, systemd units, firewall, database
commands, terminals. They stay with the operator; the gate can therefore not change itself.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from deploy.techi_ops.common import (
    OpsError,
    Refused,
    append_line,
    lock_file,
    sha256_file,
    write_exclusive,
)

STORE = Path("/var/lib/techi-release")
CONFIG = Path("/etc/techi/release-gate.json")
TECHI_DEPLOY = "/opt/techi/deploy/bin/techi-deploy"
DOCKER = "/usr/bin/docker"
SYSTEMD_RUN = "/usr/bin/systemd-run"
CGROUP = Path("/proc/self/cgroup")
UNIT = "techi-release-"
MOVED = "TECHI_RELEASE_MOVED"  # set for the unit; it can only refuse, never allow
PLAN_SECONDS = 120.0  # a dry run that hangs must not hold the lock
REQUEST_HOURS, APPROVAL_MINUTES = 24, 60
MAX_OPEN = 3  # requests that wait: the store cannot be filled up
MAX_BYTES = {"archive": 3 * 1024**3, "bundle": 200 * 1024**2, "manifest": 8 * 1024**2}
FREE_BYTES = 5 * 1024**3  # stays free after a copy: the database is on the same disk
ID = re.compile(r"[0-9a-f]{16}")
COMMIT = re.compile(r"[0-9a-f]{40}")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
LABEL = re.compile(r"[a-z0-9][a-z0-9.-]{1,40}")
FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}")
ACCOUNT = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
Execute = Callable[[Sequence[str], Path], int]


def _now() -> float:
    return time.time()


def _stamp(seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def _plain(text: str) -> str:
    """Text of a file or a tool can hold terminal control codes: the operator must see what is there."""
    return "".join(c if c == "\n" or " " <= c <= "~" else "?" for c in text)


def execute(command: Sequence[str], log: Path, seconds: float | None = None) -> int:
    """The output goes to a file, never to the caller: a caller that stops reading does not stop a deployment."""
    with open(log, "ab") as out:
        try:
            return subprocess.run(list(command), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,  # noqa: S603
                                  start_new_session=True, check=False, cwd="/", timeout=seconds,
                                  env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C.UTF-8", "HOME": "/root"}).returncode  # fmt: skip
        except subprocess.TimeoutExpired:
            out.write(b"stopped: it took too long\n")
            return 124


def in_own_unit() -> bool:
    """True inside the system unit of ``own_unit``. The kernel says so: no caller can pretend it."""
    lines = CGROUP.read_text(encoding="utf-8").splitlines()
    return any(line.startswith(f"0::/system.slice/{UNIT}") for line in lines)


def own_unit(argv: Sequence[str]) -> list[str]:
    name, uid = _caller()
    return [SYSTEMD_RUN, "--quiet", "--wait", "--collect", "--pipe", "--expand-environment=no",
            f"--unit={UNIT}{os.getpid()}-{time.time_ns()}", f"--setenv=SUDO_USER={name}", f"--setenv=SUDO_UID={uid}",
            f"--setenv={MOVED}=1",
            f"--working-directory={os.getcwd()}", "--", str(Path(sys.argv[0]).resolve()), *argv]  # fmt: skip


def _config() -> dict[str, Any]:
    try:
        info = CONFIG.stat()
        value = json.loads(CONFIG.read_text(encoding="utf-8"))
        requester, approvers = value["requester"], value["approvers"]
    except (OSError, ValueError, KeyError, TypeError):
        raise Refused(f"{CONFIG} is missing or malformed") from None
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o022:
        raise Refused(f"{CONFIG} must belong to root and be writable by root only")
    names = [requester, *approvers] if isinstance(approvers, list) else []
    if (
        len(names) < 2
        or not all(isinstance(n, str) and ACCOUNT.fullmatch(n) for n in names)
        or requester in approvers
    ):
        raise Refused(f"{CONFIG}: one requester and at least one other account as approver")
    return {"requester": requester, "approvers": approvers}


def _caller() -> tuple[str, int]:
    """The account behind sudo (sudo sets both variables itself)."""
    name, uid = os.environ.get("SUDO_USER", ""), os.environ.get("SUDO_UID", "")
    if not ACCOUNT.fullmatch(name) or name == "root" or not uid.isdigit():
        raise Refused("run it through sudo from a named account")
    return name, int(uid)


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    STORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = STORE.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) & 0o077
    ):
        raise Refused(f"{STORE} must be a directory of root with mode 0700")
    fd = os.open(STORE / "lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            lock_file(fd, 2.0)
        except BlockingIOError:
            raise Refused("another call is at work") from None
        yield
    finally:
        os.close(fd)


def _log(event: str, request: str, by: str, **more: Any) -> None:
    append_line(
        STORE / "log.jsonl",
        json.dumps({"at": _stamp(_now()), "event": event, "id": request, "by": by, **more}),
    )


def _take(source: str, kind: str, owner: int, target: Path) -> dict[str, Any]:
    """Copy one file of the caller. Root reads it, so it must be the caller's own regular file (no link, no device)."""
    name = Path(source).name
    if not FILE.fullmatch(name):
        raise Refused(f"--{kind}: letters, digits, '.', '_' and '-' only in the file name")
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise Refused(f"--{kind}: not a readable file of this account") from None
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != owner:
        os.close(fd)
        raise Refused(f"--{kind}: not a readable file of this account")
    with os.fdopen(fd, "rb") as handle:
        if info.st_size > MAX_BYTES[kind]:
            raise Refused(f"--{kind}: larger than {MAX_BYTES[kind] // 1024**2} MiB")
        if (
            shutil.disk_usage(target).free - MAX_BYTES[kind] < FREE_BYTES
        ):  # it can grow while it is read
            raise Refused("not enough free space for the copy")
        digest, size = hashlib.sha256(), 0
        with open(target / name, "xb") as out:
            os.fchmod(out.fileno(), 0o600)
            while chunk := handle.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_BYTES[kind]:  # it grew while it was read
                    raise Refused(f"--{kind}: larger than {MAX_BYTES[kind] // 1024**2} MiB")
                digest.update(chunk)
                out.write(chunk)
    return {"name": name, "sha256": digest.hexdigest(), "bytes": size}


def command(request: dict[str, Any], files: Path, *, run: bool) -> list[str]:
    """The ONE place where a request becomes arguments."""
    if request["kind"] == "api":
        args = ["apply", "--label", request["label"], "--api-image", request["api_image"]]
        args += ["--migrate"] if request["migrate"] else []
    else:
        bundle, manifest = request["files"]["bundle"], request["files"]["manifest"]
        args = ["dashboard", "--bundle", str(files / bundle["name"]), "--sha256", bundle["sha256"],
                "--manifest", str(files / manifest["name"])]  # fmt: skip
    return [TECHI_DEPLOY, *args, *(["--execute"] if run else [])]


def _read(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise OpsError(f"{path.parent.name}/{path.name} cannot be read") from None
    if not isinstance(value, dict):
        raise OpsError(f"{path.parent.name}/{path.name} is malformed")
    return value


def _load(request: str) -> tuple[Path, dict[str, Any], str]:
    if not ID.fullmatch(request):
        raise Refused("the id is 16 hex characters")
    home = STORE / request
    try:
        raw = (home / "request.json").read_bytes()
    except OSError:
        raise Refused(f"no request {request}") from None
    digest = hashlib.sha256(raw).hexdigest()
    if digest[:16] != request:
        raise Refused(f"request {request} was changed after it was made")
    return home, json.loads(raw), digest


def state(home: Path, request: dict[str, Any]) -> str:
    result = _read(home / "result.json")
    if result is not None:
        return "done" if result.get("exit") == 0 else "failed"
    if (home / "used.json").exists():
        return "started"  # running, or interrupted: look at the host before anything else
    approval = _read(home / "approval.json")
    if approval is not None:
        return "approved" if _now() < approval["expires"] else "expired"
    return "waiting" if _now() < request["expires"] else "expired"


def _requests() -> Iterator[tuple[Path, dict[str, Any], str]]:
    for home in sorted(STORE.iterdir()):
        if ID.fullmatch(home.name):
            try:
                _, request, _ = _load(home.name)
                now = state(home, request)
            except (OpsError, ValueError, KeyError, TypeError):
                request, now = {}, "damaged"
            yield home, request, now


def _tidy() -> None:
    """The copied files of an ended request go; its records stay."""
    for home, _, now in list(_requests()):
        if now in ("done", "failed", "expired"):
            shutil.rmtree(home / "files", ignore_errors=True)


def make(args: argparse.Namespace, out: Callable[[str], None], run: Execute) -> int:
    config, (name, uid) = _config(), _caller()
    if name != config["requester"]:
        raise Refused("only the release account makes a request")
    if not COMMIT.fullmatch(args.commit):
        raise Refused("--commit: 40 hex characters")
    if args.kind == "api" and not (LABEL.fullmatch(args.label) and IMAGE.fullmatch(args.api_image)):
        raise Refused("--label: lower-case letters, digits, '.', '-'; --api-image: sha256:<64 hex>")
    with _locked():
        _tidy()
        if sum(now in ("waiting", "approved", "started") for _, _, now in _requests()) >= MAX_OPEN:
            raise Refused(f"{MAX_OPEN} requests are open: wait for the operator")
        staging = STORE / ".staging"
        shutil.rmtree(staging, ignore_errors=True)  # of an interrupted call
        (staging / "files").mkdir(parents=True, mode=0o700)
        try:
            wanted = (
                {"archive": args.archive}
                if args.kind == "api"
                else {"bundle": args.bundle, "manifest": args.manifest}
            )
            given = {kind: path for kind, path in wanted.items() if path is not None}
            if len({Path(path).name for path in given.values()}) != len(given):
                raise Refused("the files need different names")
            files = {
                kind: _take(path, kind, uid, staging / "files") for kind, path in given.items()
            }
            request: dict[str, Any] = {"format": "techi-release-request/1", "kind": args.kind, "commit": args.commit,
                                       "files": files, "by": name, "at": _stamp(_now()),
                                       "expires": int(_now()) + REQUEST_HOURS * 3600}  # fmt: skip
            if args.kind == "api":
                request |= {
                    "label": args.label,
                    "api_image": args.api_image,
                    "migrate": bool(args.migrate),
                }
            code = run(command(request, staging / "files", run=False), staging / "plan.log")
            plan = _plain((staging / "plan.log").read_text(encoding="utf-8", errors="replace"))
            if code != 0:
                raise Refused(f"techi-deploy refuses this plan: {plan.strip()[-400:]}")
            if args.kind == "dashboard":  # the plan has checked the manifest against the bundle
                manifest = json.loads(
                    (staging / "files" / files["manifest"]["name"]).read_text(encoding="utf-8")
                )
                if manifest.get("commit") != args.commit:
                    raise Refused("--commit is not the commit of the manifest")
            request["plan"] = plan.replace(str(staging / "files"), "<files>").splitlines()
            raw = json.dumps(request, indent=1, sort_keys=True).encode()
            identity = hashlib.sha256(raw).hexdigest()[:16]
            write_exclusive(staging / "request.json", raw)
            os.rename(staging, STORE / identity)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        _log("requested", identity, name)
    out(
        f"request {identity} waits for the operator: sudo /opt/techi/deploy/bin/techi-release-approve {identity}"
    )
    return 0


def describe(request: dict[str, Any], identity: str) -> list[str]:
    lines = [f"Request {identity} of {request['by']}, {request['at']}", f"  kind      {request['kind']}",
             # the manifest of a dashboard comes from the requester too: that it names the same commit proves no origin
             f"  commit    {request['commit']} (as stated by the requester, NOT checked)"]  # fmt: skip
    if request["kind"] == "api":
        lines += [f"  label     {request['label']}", f"  image     {request['api_image']}",
                  f"  migration {'YES: the database schema changes' if request['migrate'] else 'no'}"]  # fmt: skip
        if not request["files"]:
            lines.append("  archive   none: the image is already on this host")
    lines += [f"  {kind:<9} {f['name']} ({f['bytes']} bytes)\n            sha256 {f['sha256']}"
              for kind, f in sorted(request["files"].items())]  # fmt: skip
    return [*lines, "  plan of techi-deploy:", *(f"    {_plain(line)}" for line in request["plan"])]


def approve(identity: str, out: Callable[[str], None], ask: Callable[[str], str]) -> int:
    config, (name, _) = _config(), _caller()
    if name not in config["approvers"]:
        raise Refused("this account cannot approve")
    home, request, digest = _load(identity)
    if state(home, request) != "waiting":
        raise Refused(f"request {identity} is {state(home, request)}, not waiting")
    for line in describe(request, identity):
        out(line)
    out("Nothing above proves where the files come from. Compare the image id or the sha256 with a source of your own")
    out("(the release record of CI, or your own build of that commit), never with a text of the requester.")
    if (
        ask(f"Type the id to approve (valid {APPROVAL_MINUTES} minutes, one run): ").strip()
        != identity
    ):
        raise Refused("not approved")
    with _locked():
        if _load(identity)[2] != digest or state(home, request) != "waiting":
            raise Refused("the request changed while it was read")
        now = _now()
        write_exclusive(home / "approval.json", json.dumps(
            {"request_sha256": digest, "by": name, "at": _stamp(now), "expires": int(now) + APPROVAL_MINUTES * 60}).encode())  # fmt: skip
        _log("approved", identity, name)
    out(f"approved: {identity}")
    return 0


def run_approved(identity: str, out: Callable[[str], None], run: Execute) -> int:
    config, (name, _) = _config(), _caller()
    if name != config["requester"]:
        raise Refused("only the release account runs a request")
    with _locked():  # held to the end: one deployment at a time
        home, request, digest = _load(identity)
        now = state(home, request)
        if now != "approved":
            raise Refused(f"request {identity} is {now}, not approved")
        unclear = [
            (other.name, its) for other, _, its in _requests() if its in ("started", "damaged")
        ]
        if unclear:
            raise Refused(
                f"request {unclear[0][0]} is {unclear[0][1]}: the operator checks the host first (runbook, 2a)"
            )
        approval = _read(home / "approval.json") or {}
        if (
            approval.get("request_sha256") != digest
            or approval.get("by") not in config["approvers"]
        ):
            raise Refused("the approval does not belong to this request")
        files = home / "files"
        for kind, item in request["files"].items():
            if sha256_file(files / item["name"]) != item["sha256"]:
                raise Refused(f"the stored {kind} was changed after the request")
        write_exclusive(home / "used.json", json.dumps({"at": _stamp(_now()), "by": name}).encode())
        _log("started", identity, name)
        steps = [command(request, files, run=True)]
        if "archive" in request["files"]:
            steps.insert(
                0, [DOCKER, "load", "--input", str(files / request["files"]["archive"]["name"])]
            )
        # a handler that does nothing, not SIG_IGN: the steps start with the default signals
        previous = {
            s: signal.signal(s, lambda *_: None)
            for s in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)
        }
        code = 1
        try:
            for step in steps:
                code = 1  # a step that cannot even start is a failure
                code = run(step, home / "run.log")
                if code != 0:
                    break
        finally:
            write_exclusive(
                home / "result.json", json.dumps({"at": _stamp(_now()), "exit": code}).encode()
            )
            _log("finished", identity, name, exit=code)
            for number, handler in previous.items():
                signal.signal(number, handler)
        _tidy()
    out(_plain((home / "run.log").read_text(encoding="utf-8", errors="replace"))[-6000:].rstrip())
    out(
        f"request {identity}: {'done' if code == 0 else f'FAILED (exit {code}); the approval is used up'}"
    )
    return 0 if code == 0 else 1


def show(out: Callable[[str], None]) -> int:
    _config()
    with _locked():
        rows = [f"{home.name}  {now:<9}" + (f" {r['kind']:<9} commit {r['commit'][:12]}  {r['at']}" if r else "")
                for home, r, now in _requests()]  # fmt: skip
    for row in rows or ["no request"]:
        out(row)
    return 0


def _guard(call: Callable[[], int], prog: str) -> int:
    os.umask(0o077)
    try:
        if os.geteuid() != 0:
            raise Refused("run it through sudo")
        return call()
    except OpsError as error:
        print(f"{prog}: refused: {error}", file=sys.stderr)
        return error.exit_code
    except (OSError, ValueError) as error:  # no path and no content in the answer
        print(f"{prog}: failed: {type(error).__name__}", file=sys.stderr)
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="techi-release", description=(__doc__ or "").split("\n\n")[0], allow_abbrev=False
    )
    sub = parser.add_subparsers(dest="action", required=True)
    kinds = sub.add_parser(
        "request", help="ask for a deployment; nothing is installed"
    ).add_subparsers(dest="kind", required=True)
    api = kinds.add_parser("api", allow_abbrev=False)
    api.add_argument("--label", required=True)
    api.add_argument("--api-image", required=True)
    api.add_argument(
        "--archive", help="the image archive; without it the image is already on the host"
    )
    api.add_argument("--migrate", action="store_true")
    page = kinds.add_parser("dashboard", allow_abbrev=False)
    page.add_argument("--bundle", required=True)
    page.add_argument("--manifest", required=True)
    for kind in (api, page):
        kind.add_argument("--commit", required=True)
    sub.add_parser("status", help="the requests and their state")
    sub.add_parser("run", help="run an approved request, once").add_argument("id")
    args = parser.parse_args(argv)

    def work() -> int:
        if not in_own_unit():
            if os.environ.get(
                MOVED
            ):  # no second move: without cgroup v2 it would start itself for ever
                raise Refused("this host does not show the system unit (cgroup v2 is needed)")
            given = list(sys.argv[1:] if argv is None else argv)
            os.execve(SYSTEMD_RUN, own_unit(given), {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"})  # noqa: S606
        if args.action == "request":
            return make(args, print, partial(execute, seconds=PLAN_SECONDS))
        return run_approved(args.id, print, execute) if args.action == "run" else show(print)

    return _guard(work, "techi-release")


def main_approve(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="techi-release-approve", description="The operator approves one request."
    )
    parser.add_argument("id")
    args = parser.parse_args(argv)

    def ask(question: str) -> str:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise Refused("an approval is typed at a terminal")
        return input(question)

    return _guard(lambda: approve(args.id, print, ask), "techi-release-approve")

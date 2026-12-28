#!/usr/bin/env python3
"""Build and verify TECHI release images as checksum-verified archives (R5-B4).

Python standard library only (it also runs on the VM host). Nothing is pushed anywhere:

    python3 tools/release/release.py build  --out DIR [--image api|backup|worker|sandbox] [--platform linux/amd64]
                                            [--release VERSION] [--postgres-image REF] [--allow-dirty]
                                            [--scan-with GRYPE --grype-config FILE]
    python3 tools/release/release.py build  --image dashboard --out DIR [--npm-audit]
    python3 tools/release/release.py verify --manifest FILE [--load] [--expect-platform P]
                                            [--allowed-signers FILE --identity NAME]  (optional)
                                            [--allow-unscanned]  (never for the VM)
    python3 tools/release/release.py sign   --manifest FILE --key ~/.ssh/KEY
    python3 tools/release/release.py build-set --out DIR [--images api,worker,sandbox,backup,edge,mt5] [...]
    python3 tools/release/release.py attest --manifest FILE --from REF [--syft PATH] [--gitleaks PATH]
    python3 tools/release/release.py verify-set --manifest release-<commit>.json
    python3 tools/release/release.py timing --manifest release-<commit>.json [--transfer-seconds N] [--recreate-seconds N]
    python3 tools/release/release.py bundle --manifest release-<commit>.json --age PATH --recipients FILE

``build`` (CI or the operator's workstation, never the 1 GB VM) builds one platform with
``MAQ_BUILD_COMMIT``/``MAQ_BUILD_BRANCH`` from git, saves the image with ``docker save`` and
writes, next to the archive:

* ``<name>.manifest.json``: commit, branch, platform, image id (the content-addressed config
  digest, ``sha256:…``), archive SHA-256 and size, the base image references and the tool
  versions;
* ``<name>.sha256``: ``sha256sum -c`` lines for the archive and the manifest.

``build --scan-with`` runs Grype on the image it has just built (by its tag, recorded with the
image id) and refuses to write a manifest when a Critical finding remains after the reviewed
waivers: the archive and the scanned image are the same image (R5-D P2-3).

``verify`` fails closed (exit 1) unless the archive's SHA-256 matches the manifest, the
signature, when ``--allowed-signers`` is given, is a valid OpenSSH signature (``ssh-keygen -Y``;
OPTIONAL since operator decision OD-38 of 2026-12-04: release signing is no longer a deployment gate,
``--allow-unsigned`` is accepted and changes nothing), it records a passing scan of the same image id
(unless ``--allow-unscanned``) and its platform is ``--expect-platform`` (default
``linux/amd64``, the VM). With ``--load`` it then loads the archive and checks that the
loaded image id, architecture, user (10001:10001) and revision label match the manifest, and
prints the immutable reference to put in ``TECHI_API_IMAGE`` (``sha256:<image id>``).

Images (P1-05, 2026-12-09): ``api`` and ``backup`` as before; ``worker`` (the research worker control plane,
``docker/research-engine/Dockerfile --target worker`` with the PostgreSQL driver and the build-time check of
``TECHI_WORKER_CODE_SHA256`` = the SHA-256 of ``deploy/research-worker/research_worker.py`` at the built commit,
recorded in the manifest and re-checked against the image label by ``verify --load``) and ``sandbox`` (the research
engine sandbox, the default target, no database driver; pinned by image id in the launcher configuration, so a new
sandbox is a separate decision). P1-05 adds ``edge`` (``docker/edge``: the one digest-pinned Caddy image plus the
zlib fix; the pin is ``--caddy-image`` or the one in ``compose.yaml``) and ``mt5`` (``docker/mt5``, linux/amd64 only,
DEMO gateway). The research validator is not built here.

Dashboard bundle (P1 component deployment, 2026-12-21): ``build --image dashboard`` is not an image. It builds the
``web`` stage of ``docker/api/Dockerfile`` (the same pinned Node image, ``npm ci`` and build command as the API image)
from a ``git archive`` of the commit, so untracked files cannot enter, and writes ``techi-dashboard-<commit12>.tar``
(only ``dist/``; sorted, no times or owners, not compressed: the same files give the same bytes on every machine),
its ``.manifest.json`` (``techi-dashboard-bundle/1``: commit, Node pin, lockfile sha256, npm audit result, every file
with its SHA-256) and ``.sha256``. ``--npm-audit`` runs ``npm audit`` in that stage (needs the registry) and refuses a
high or critical finding; without it the manifest says ``not_run``. ``techi-deploy dashboard`` verifies and installs
the bundle; it is never loaded into Docker and never part of ``build-set``.

One release from one commit (P1-05): ``build-set`` builds every listed image from ONE commit (the commit is re-read
after each build; a moving HEAD aborts) and writes ``release-<commit12>.json`` (``techi-release-set/1``): every image
manifest with its image id and archive SHA-256, plus a ``timings`` block (``build_seconds`` per image filled by the
build; ``transfer_seconds`` and ``recreate_seconds`` ``null`` until ``timing`` records them after the transfer and
the recreate) that is the template for the deployment JSON. ``verify-set`` runs ``verify`` on every member. Every
image manifest also records ``timings.build_seconds`` (docker buildx build only).

Supply chain (P1-14): ``attest`` writes, next to an image manifest, the Syft SBOM (CycloneDX JSON) of the archive and
the Gitleaks report of the release commit range ``--from REF..<commit>`` plus ``<name>.supply-chain.json`` holding
the SHA-256 of both reports (the Grype result is already in the manifest). The tools are NEVER searched on PATH: they
run only from an explicit ``--syft`` / ``--gitleaks`` path (the approved binary); without it the step is BLOCKED
(exit 3), not skipped. ``verify`` checks the sidecar when it exists (a mismatch of an SBOM or Gitleaks hash, image
id, archive or commit fails) and requires it only with ``--require-supply-chain``; without a sidecar it prints a
WARNING line and passes, until syft, gitleaks and age are approved (``--allow-no-supply-chain`` is a no-op alias).

Image bundle (P1-05): ``bundle`` seals the verified archives, manifests and checksums of a release set into one
age-encrypted tar for off-VM storage. It is BLOCKED (exit 3) unless ``--age`` names the approved age binary (D-06) and
``--recipients`` a public recipients file; no plaintext tar is ever written (the tar streams into ``age``).

Exit codes: 0 ok, 1 failed, 3 BLOCKED (a tool that is not approved or not installed).

Rollback = point ``TECHI_API_IMAGE`` at an earlier verified image id (deploy/runbooks/rollback.md).
A private registry (GHCR, OD-10) would replace the archive transport; it is not chosen here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FORMAT = "techi-release/1"
SIGNATURE_NAMESPACE = "techi-release"
DIGEST_REF = re.compile(r"@sha256:[0-9a-f]{64}$")
IMAGE_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
RELEASE = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+(?:[-.][A-Za-z0-9]+)*")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
IMAGES: dict[str, dict[str, Any]] = {
    "api": {"dockerfile": "docker/api/Dockerfile", "repository": "techi-api",
            "user": "10001:10001"},
    "backup": {"dockerfile": "docker/backup/Dockerfile", "repository": "techi-backup",
               "user": "postgres"},
    # docker/research-engine/Dockerfile: worker = control plane (PostgreSQL driver, its code at /opt/research-worker),
    # sandbox = the default target (one job per container, no database driver)
    "worker": {"dockerfile": "docker/research-engine/Dockerfile", "repository": "techi-research-worker",
               "user": "10001:10001", "target": "worker", "build_args": {"UV_EXTRAS": "--extra postgres"},
               "code_file": "deploy/research-worker/research_worker.py"},
    "sandbox": {"dockerfile": "docker/research-engine/Dockerfile", "repository": "techi-research-engine",
                "user": "10001:10001", "target": "sandbox"},
    # docker/edge/Dockerfile: the official Caddy image + the zlib fix. The image keeps the official (root) default
    # user; compose.yaml runs it as 10002:10002. CADDY_IMAGE has no default: --caddy-image or the pin in compose.yaml.
    "edge": {"dockerfile": "docker/edge/Dockerfile", "repository": "techi-edge", "user": "",
             "digest_arg": ("CADDY_IMAGE", "--caddy-image")},
    # docker/mt5/Dockerfile: Ubuntu + WineHQ, amd64 only (no other platform exists for it), DEMO accounts only
    "mt5": {"dockerfile": "docker/mt5/Dockerfile", "repository": "techi-mt5", "user": "10003:10003",
            "platforms": ("linux/amd64",)},
    # docker/assistant/Dockerfile: the official Claude Code binary (checked sum) and the assistant's runner (OD-59)
    "assistant": {"dockerfile": "docker/assistant/Dockerfile", "repository": "techi-assistant", "user": "10004:10004"},
}  # fmt: skip
DASHBOARD = "dashboard"  # a bundle of files, not an image: never in IMAGES or a release set
DASHBOARD_FORMAT = "techi-dashboard-bundle/1"  # = deploy/techi_ops/deploy.py DASHBOARD_FORMAT
DASHBOARD_DOCKERFILE = "docker/api/Dockerfile"
SET_FORMAT = "techi-release-set/1"
SUPPLY_FORMAT = "techi-supply-chain/1"
#: the images ``build-set`` builds by default (backup needs --postgres-image, edge a Caddy pin: both are resolved there)
DEFAULT_SET = ("api", "worker", "sandbox", "backup", "edge", "mt5", "assistant")
CADDY_PIN = re.compile(r"^\s*CADDY_IMAGE:\s*(\S+@sha256:[0-9a-f]{64})\s*$", re.M)
#: images whose Dockerfile labels org.opencontainers.image.revision with MAQ_BUILD_COMMIT (checked by verify --load)
REVISION_LABELLED = frozenset({"api", "worker", "sandbox", "mt5", "assistant"})
WORKER_CODE_LABEL = "org.techi.worker-code.sha256"


spawn = (
    subprocess.Popen
)  # argv list, shell=False: the approved age binary (a test seam, like ``run``)


class ReleaseError(RuntimeError):
    exit_code = 1


class Blocked(ReleaseError):
    """Needs a tool or a decision that is not approved or provisioned yet (exit 3, never a silent skip)."""

    exit_code = 3


def run(args: list[str], *, cwd: Path | None = None) -> str:
    # argv list, shell=False: fixed tools (git, docker) with arguments built here
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode != 0:
        raise ReleaseError(f"{' '.join(args[:3])} failed: {result.stderr.strip()[-500:]}")
    return result.stdout.strip()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def base_images(dockerfile: Path) -> dict[str, str]:
    """``ARG NAME=image@sha256:…`` defaults of the Dockerfile (what the build pinned)."""
    found = {}
    for match in re.finditer(r"^ARG\s+(\w+_IMAGE)=(\S+)$", dockerfile.read_text(), re.M):
        found[match.group(1)] = match.group(2)
    return found


def compose_pin(arg_name: str) -> str | None:
    """The one digest pin of a build argument in compose.yaml (the edge image's Caddy pin has a single source)."""
    compose = ROOT / "compose.yaml"
    if arg_name != "CADDY_IMAGE" or not compose.is_file():
        return None
    found = CADDY_PIN.findall(compose.read_text())
    return found[0] if len(set(found)) == 1 else None


def dashboard_files(dist: Path) -> dict[str, str]:
    """Every file of the built dashboard with its SHA-256; anything that is not a plain file refuses."""
    files: dict[str, str] = {}
    for path in sorted(dist.rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ReleaseError(f"{path.name} in the built dashboard is not a plain file")
        if path.is_file():
            files[path.relative_to(dist).as_posix()] = sha256_file(path)
    if "index.html" not in files or not any(name.startswith("assets/") for name in files):
        raise ReleaseError("the web stage produced no index.html or no assets/")
    return files


def write_dashboard_archive(dist: Path, files: dict[str, str], archive: Path) -> None:
    """The same files give the same bytes: sorted names, no times, owners or directories, no compression."""
    with tarfile.open(archive, "x", format=tarfile.PAX_FORMAT) as tar:
        for name in sorted(files):
            info = tarfile.TarInfo(f"dist/{name}")
            info.size, info.mode = (dist / name).stat().st_size, 0o644
            with open(dist / name, "rb") as handle:
                tar.addfile(info, handle)


def npm_audit(tag: str, platform: str) -> dict[str, Any]:
    """``npm audit`` with the web stage's own npm and lockfile; high or critical refuses, like the CI audit job."""
    # argv list, shell=False; npm audit exits 1 when it finds something, so the report decides, not the exit code
    result = subprocess.run(["docker", "run", "--rm", "--platform", platform, tag, "npm", "audit", "--json"],  # noqa: S603, S607
                            capture_output=True, text=True, check=False)  # fmt: skip
    try:
        found = json.loads(result.stdout)["metadata"]["vulnerabilities"]
        counts = {level: int(found[level]) for level in ("low", "moderate", "high", "critical")}
    except (ValueError, KeyError, TypeError):
        raise ReleaseError("npm audit gave no report (is the registry reachable?); build without --npm-audit to "
                           "record it as not_run") from None  # fmt: skip
    if counts["high"] or counts["critical"]:
        raise ReleaseError(f"npm audit found {counts['high']} high and {counts['critical']} critical finding(s)")
    return {"status": "passed", **counts}


def build_dashboard(args: argparse.Namespace) -> dict[str, Any]:
    if args.release is not None or args.scan_with:
        raise ReleaseError("--release and --scan-with are for images; the dashboard bundle takes --npm-audit")
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    dirty = bool(run(["git", "status", "--porcelain"], cwd=ROOT))
    if dirty and not args.allow_dirty:
        raise ReleaseError("the working tree has uncommitted changes; a release is built from "
                           "a commit (use --allow-dirty only for a local test)")  # fmt: skip
    commit = run(["git", "rev-parse", "HEAD"], cwd=ROOT)
    short = commit[:12] + ("-dirty" if dirty else "")
    archive = out / f"techi-dashboard-{short}.tar"
    if archive.exists():
        raise ReleaseError(f"{archive.name} already exists (releases are never overwritten)")
    tag = f"techi-dashboard-web:{short}"
    with tempfile.TemporaryDirectory(prefix="techi-dashboard-") as folder:
        context = ROOT  # --allow-dirty: the working tree, for a local test (techi-deploy refuses a dirty manifest)
        if not dirty:
            context = Path(folder) / "source"
            source = Path(folder) / "source.tar"
            run(["git", "archive", "--format=tar", "-o", str(source), commit, "dashboard", DASHBOARD_DOCKERFILE,
                 ".dockerignore"], cwd=ROOT)  # fmt: skip
            with tarfile.open(source) as tar:
                tar.extractall(context, filter="data")
        started = time.monotonic()
        run(["docker", "buildx", "build", "--platform", args.platform, "--load", "--provenance=false",
             "-f", DASHBOARD_DOCKERFILE, "--target", "web", "-t", tag, "."], cwd=context)  # fmt: skip
        build_seconds = round(time.monotonic() - started, 1)
        audit = npm_audit(tag, args.platform) if args.npm_audit else {"status": "not_run"}
        container = run(["docker", "create", "--platform", args.platform, tag])  # created to copy from, never started
        try:
            run(["docker", "cp", f"{container}:/src/dashboard/dist", str(Path(folder) / "dist")])
        finally:
            run(["docker", "rm", container])
        dist = Path(folder) / "dist"
        files = dashboard_files(dist)
        write_dashboard_archive(dist, files, archive)
        manifest = {
            "format": DASHBOARD_FORMAT,
            "commit": commit,
            "branch": run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT),
            "dirty": dirty,
            "archive": archive.name,
            "archive_sha256": sha256_file(archive),
            "archive_bytes": archive.stat().st_size,
            "files": files,
            "node_image": base_images(context / DASHBOARD_DOCKERFILE).get("NODE_IMAGE"),
            "package_lock_sha256": sha256_file(context / "dashboard" / "package-lock.json"),
            "platform": args.platform,
            "npm_audit": audit,
            "built_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "timings": {"build_seconds": build_seconds},
        }
    os.chmod(archive, 0o644)
    manifest_path = archive.with_suffix(".manifest.json")
    write_json_atomic(manifest_path, manifest)
    archive.with_suffix(".sha256").write_text(f"{manifest['archive_sha256']}  {archive.name}\n"
                                              f"{sha256_file(manifest_path)}  {manifest_path.name}\n")  # fmt: skip
    return manifest


def build(args: argparse.Namespace) -> dict[str, Any]:
    if args.image == DASHBOARD:
        return build_dashboard(args)
    if getattr(args, "npm_audit", False):
        raise ReleaseError("--npm-audit is for --image dashboard only")
    spec = IMAGES[args.image]
    release = args.release
    if release is not None and (args.image != "api" or not RELEASE.fullmatch(release)):
        raise ReleaseError("--release requires an API image and a version such as v03.5.0")
    if args.platform not in spec.get("platforms", (args.platform,)):
        raise ReleaseError(f"{args.image} is built for {', '.join(spec['platforms'])} only")
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    dirty = bool(run(["git", "status", "--porcelain"], cwd=ROOT))
    if dirty and not args.allow_dirty:
        raise ReleaseError("the working tree has uncommitted changes; a release is built from "
                           "a commit (use --allow-dirty only for a local test)")  # fmt: skip
    commit = run(["git", "rev-parse", "HEAD"], cwd=ROOT)
    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT)
    arch = args.platform.split("/", 1)[1]
    short = commit[:12] + ("-dirty" if dirty else "")
    name = f"{spec['repository']}-{short}-{args.platform.replace('/', '-')}"
    archive = out / f"{name}.tar"
    if archive.exists():
        raise ReleaseError(f"{archive.name} already exists (releases are never overwritten)")
    tag = f"{spec['repository']}:{short}"
    command = ["docker", "buildx", "build", "--platform", args.platform, "--load",
               "--provenance=false", "-f", spec["dockerfile"], "-t", tag,
               "--build-arg", f"MAQ_BUILD_COMMIT={commit}",
               "--build-arg", f"MAQ_BUILD_BRANCH={branch}"]  # fmt: skip
    if release is not None:
        command += ["--build-arg", f"MAQ_BUILD_RELEASE={release}"]
    if "target" in spec:
        command += ["--target", spec["target"]]
    for key, value in sorted(spec.get("build_args", {}).items()):
        command += ["--build-arg", f"{key}={value}"]
    code_sha256 = None
    if "code_file" in spec:  # the Dockerfile refuses a build whose code does not match this hash
        code_sha256 = sha256_file(ROOT / spec["code_file"])
        command += ["--build-arg", f"TECHI_WORKER_CODE_SHA256={code_sha256}"]
    bases = base_images(ROOT / spec["dockerfile"])
    if args.image == "backup":
        if not args.postgres_image or not DIGEST_REF.search(args.postgres_image):
            raise ReleaseError("--postgres-image must be the verified, digest-pinned image "
                               "(B-OP-2: PostgreSQL 18.7 is not pinned yet)")  # fmt: skip
        command += ["--build-arg", f"POSTGRES_IMAGE={args.postgres_image}"]
        bases["POSTGRES_IMAGE"] = args.postgres_image
    if (
        "digest_arg" in spec
    ):  # edge: the Dockerfile has no default for the Caddy pin and fails closed without it
        arg_name, flag = spec["digest_arg"]
        pin = getattr(args, flag.lstrip("-").replace("-", "_"), None) or compose_pin(arg_name)
        if not pin or not DIGEST_REF.search(pin):
            raise ReleaseError(f"{flag} must be a digest-pinned image reference")
        command += ["--build-arg", f"{arg_name}={pin}"]
        bases[arg_name] = pin
    build_started = time.monotonic()
    run([*command, "."], cwd=ROOT)
    build_seconds = round(time.monotonic() - build_started, 1)
    image = json.loads(run(["docker", "image", "inspect", tag]))[0]
    if image.get("Architecture") != arch:
        raise ReleaseError(f"built {image.get('Architecture')}, expected {arch}")
    if (
        code_sha256 is not None
        and ((image.get("Config") or {}).get("Labels") or {}).get(WORKER_CODE_LABEL) != code_sha256
    ):
        raise ReleaseError(f"built image does not carry {WORKER_CODE_LABEL}={code_sha256}")
    scan = scan_image(args, tag, image["Id"]) if args.scan_with else None
    run(["docker", "save", "-o", str(archive), tag])
    os.chmod(archive, 0o644)
    manifest = {
        "format": FORMAT,
        "image": args.image,
        "repository": spec["repository"],
        "tag": tag,
        "commit": commit,
        "branch": branch,
        "dirty": dirty,
        "platform": args.platform,
        "image_id": image["Id"],
        "user": spec["user"],
        "archive": archive.name,
        "archive_sha256": sha256_file(archive),
        "archive_bytes": archive.stat().st_size,
        "base_images": bases,
        "built_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tools": {"docker": run(["docker", "version", "--format", "{{.Client.Version}}"]),
                  "buildx": run(["docker", "buildx", "version"])},
        "scan": scan,
        "timings": {"build_seconds": build_seconds},
    }  # fmt: skip
    if release is not None:
        manifest["release"] = release
    if "target" in spec:
        manifest["target"] = spec["target"]
    if code_sha256 is not None:
        manifest["worker_code_sha256"] = code_sha256
    manifest_path = out / f"{name}.manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    sums = out / f"{name}.sha256"
    sums.write_text(f"{manifest['archive_sha256']}  {archive.name}\n"
                    f"{sha256_file(manifest_path)}  {manifest_path.name}\n")  # fmt: skip
    return manifest


def scan_image(args: argparse.Namespace, tag: str, image_id: str) -> dict[str, Any]:
    """Grype on the image just built; Critical after the reviewed waivers refuses the build."""
    command = [args.scan_with, f"docker:{tag}", "-o", "json"]
    if args.grype_config:
        command += ["--config", args.grype_config]
    report = json.loads(run(command))
    counts: dict[str, int] = {}
    for match in report.get("matches", []):
        severity = str((match.get("vulnerability") or {}).get("severity", "Unknown"))
        counts[severity] = counts.get(severity, 0) + 1
    version = run([args.scan_with, "version"]).splitlines()
    result = {"tool": "grype", "version": next((v for v in version if "Version" in v), "unknown"),
              "image_id": image_id, "critical": counts.get("Critical", 0),
              "high": counts.get("High", 0), "passed": counts.get("Critical", 0) == 0}  # fmt: skip
    if not result["passed"]:
        raise ReleaseError(f"Grype found {result['critical']} Critical finding(s) in {tag}; "
                           "no manifest written")  # fmt: skip
    return result


def stem_of(manifest_path: Path) -> str:
    suffix = ".manifest.json"
    if not manifest_path.name.endswith(suffix):
        raise ReleaseError(f"{manifest_path.name} is not a <name>.manifest.json file")
    return manifest_path.name[: -len(suffix)]


def tool_path(value: str | None, what: str, flag: str) -> str:
    """An approved tool is named by an explicit path; PATH is never searched (unapproved = BLOCKED, exit 3)."""
    if not value or not Path(value).is_file() or not os.access(value, os.X_OK):
        raise Blocked(f"{what} is not installed or not approved: pass {flag} <path to the approved binary> "
                      "(operator approval required); nothing was run")  # fmt: skip
    return value


def tool_version(tool: str, *flags: str) -> str:
    lines = run([tool, *(flags or ("version",))]).splitlines()
    return next(
        (v.strip() for v in lines if "version" in v.lower()), lines[0] if lines else "unknown"
    )


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)


def attest(args: argparse.Namespace) -> dict[str, Any]:
    """P1-14: Syft SBOM of the archive + Gitleaks over the release commit range, archived with their SHA-256."""
    manifest_path = Path(args.manifest).resolve()
    manifest = load_manifest(manifest_path)
    # both tools are checked before either runs: the step is all-or-nothing
    syft = tool_path(args.syft, "syft (SBOM generator)", "--syft")
    gitleaks = tool_path(args.gitleaks, "gitleaks (secret scan)", "--gitleaks")
    out = manifest_path.parent
    name = stem_of(manifest_path)
    archive = out / manifest["archive"]
    if not archive.is_file() or sha256_file(archive) != manifest["archive_sha256"]:
        raise ReleaseError(f"{manifest['archive']} is missing or does not match the manifest")
    sidecar = out / f"{name}.supply-chain.json"
    if sidecar.exists():
        raise ReleaseError(f"{sidecar.name} already exists (releases are never overwritten)")
    commit = manifest["commit"]
    base = run(["git", "rev-parse", "--verify", f"{args.base}^{{commit}}"], cwd=ROOT)
    run(
        ["git", "merge-base", "--is-ancestor", base, commit], cwd=ROOT
    )  # --from must be an ancestor of the release
    sbom = out / f"{name}.sbom.cdx.json"
    run([syft, f"docker-archive:{archive}", "-o", f"cyclonedx-json={sbom}"])
    report = out / f"{name}.gitleaks.json"
    # --redact: the archived report never carries the secret itself; exit 1 on any finding fails the step
    run([gitleaks, "git", "--log-opts", f"{base}..{commit}", "--report-format", "json", "--report-path",
         str(report), "--redact", "--no-banner", "--exit-code", "1", str(ROOT)])  # fmt: skip
    try:
        findings = len(json.loads(report.read_text() or "[]"))
    except ValueError:
        raise ReleaseError("the gitleaks report is not JSON") from None
    if findings:
        raise ReleaseError(f"gitleaks reported {findings} finding(s) in {base[:12]}..{commit[:12]}")
    for artefact in (sbom, report):
        if not artefact.is_file():
            raise ReleaseError(f"{artefact.name} was not produced")
    record = {
        "format": SUPPLY_FORMAT, "image": manifest["image"], "commit": commit,
        "image_id": manifest["image_id"], "archive_sha256": manifest["archive_sha256"],
        "sbom": {"file": sbom.name, "sha256": sha256_file(sbom), "tool": "syft",
                 "version": tool_version(syft), "format": "cyclonedx-json"},
        "gitleaks": {"file": report.name, "sha256": sha256_file(report), "tool": "gitleaks",
                     "version": tool_version(gitleaks), "from": base, "to": commit, "findings": findings},
        "grype": manifest.get("scan"),
        "attested_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }  # fmt: skip
    write_json_atomic(sidecar, record)
    return {"supply_chain": sidecar.name, "sbom": record["sbom"], "gitleaks": record["gitleaks"]}


def check_supply_chain(
    manifest_path: Path, manifest: dict[str, Any], *, required: bool = False
) -> dict[str, Any] | None:
    """verify: a sidecar that exists must name this image and archive and match its report hashes (else exit 1).

    A missing sidecar fails only when ``required``; otherwise a WARNING goes to stderr and verify passes (None)."""
    sidecar = manifest_path.with_name(f"{stem_of(manifest_path)}.supply-chain.json")
    if not sidecar.is_file():
        if required:
            raise ReleaseError(
                f"{sidecar.name} is missing (run release.py attest; --require-supply-chain is set)"
            )
        print(f"release verify: WARNING: no supply-chain sidecar ({sidecar.name}): no SBOM or gitleaks evidence "
              "was checked for this archive", file=sys.stderr)  # fmt: skip
        return None
    try:
        record = json.loads(sidecar.read_text())
        sbom, secrets = record["sbom"], record["gitleaks"]
    except (ValueError, KeyError, TypeError):
        raise ReleaseError(f"{sidecar.name} is malformed") from None
    if (record.get("format") != SUPPLY_FORMAT or record.get("commit") != manifest["commit"]
            or record.get("image_id") != manifest["image_id"]
            or record.get("archive_sha256") != manifest["archive_sha256"]):  # fmt: skip
        raise ReleaseError(f"{sidecar.name} does not describe this archive")
    for part in (sbom, secrets):
        file = str(part.get("file", ""))
        path = manifest_path.with_name(file)
        if not file or "/" in file or not path.is_file():
            raise ReleaseError(f"supply-chain artefact {file or '?'} is missing")
        if sha256_file(path) != part.get("sha256"):
            raise ReleaseError(f"supply-chain artefact {file} SHA-256 mismatch")
    if secrets.get("findings") != 0 or secrets.get("to") != manifest["commit"]:
        raise ReleaseError("the recorded gitleaks scan is not a clean scan of the release commit")
    return {"sidecar": sidecar.name, "sbom": sbom["file"], "gitleaks": secrets["file"]}


def build_set(args: argparse.Namespace) -> dict[str, Any]:
    """P1-05: every image from ONE commit into one release manifest (with the timing fields)."""
    images = [i.strip() for i in args.images.split(",") if i.strip()]
    unknown = [i for i in images if i not in IMAGES]
    if not images or unknown or len(set(images)) != len(images):
        raise ReleaseError(f"--images must be distinct names of {', '.join(sorted(IMAGES))}")
    out = Path(args.out).resolve()
    commit = run(["git", "rev-parse", "HEAD"], cwd=ROOT)
    set_path = out / f"release-{commit[:12]}{'-dirty' if args.allow_dirty else ''}.json"
    if set_path.exists():
        raise ReleaseError(
            f"{set_path.name} already exists (releases are never overwritten; use a fresh --out)"
        )
    members: list[dict[str, Any]] = []
    for image in images:
        member_args = argparse.Namespace(**{**vars(args), "image": image,
                                            "release": args.release if image == "api" else None})  # fmt: skip
        manifest = build(member_args)
        if manifest["commit"] != commit:
            raise ReleaseError(f"HEAD moved during the build ({commit[:12]} -> {manifest['commit'][:12]}): "
                               "a release set is built from one commit")  # fmt: skip
        manifest_path = out / f"{manifest['archive'][: -len('.tar')]}.manifest.json"
        members.append({"image": image, "repository": manifest["repository"], "tag": manifest["tag"],
                        "image_id": manifest["image_id"], "archive": manifest["archive"],
                        "archive_sha256": manifest["archive_sha256"], "archive_bytes": manifest["archive_bytes"],
                        "manifest": manifest_path.name, "manifest_sha256": sha256_file(manifest_path),
                        "build_seconds": manifest["timings"]["build_seconds"]})  # fmt: skip
    build_seconds = {m["image"]: m["build_seconds"] for m in members}
    record = {
        "format": SET_FORMAT, "commit": commit, "branch": run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT),
        "dirty": bool(args.allow_dirty), "platform": args.platform, "images": members,
        "built_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        # the deployment JSON template: build seconds are measured here; the transfer to the VM and the recreate of
        # the affected services are recorded by `timing` after they happened (null = not measured yet)
        "timings": {"build_seconds": build_seconds, "build_seconds_total": round(sum(build_seconds.values()), 1),
                    "transfer_seconds": None, "recreate_seconds": None},
        "bundle": None,
    }  # fmt: skip
    write_json_atomic(set_path, record)
    return {
        "release_set": set_path.name,
        "commit": commit,
        "images": {m["image"]: m["image_id"] for m in members},
    }


def load_set(path: Path) -> dict[str, Any]:
    try:
        record = json.loads(path.read_text())
        members = record["images"]
        valid = record["format"] == SET_FORMAT and isinstance(members, list) and members
    except (OSError, ValueError, KeyError, TypeError):
        raise ReleaseError("release set unreadable or malformed") from None
    if not valid or not COMMIT.match(str(record.get("commit"))):
        raise ReleaseError("release set is malformed")
    return dict(record)


def verify_set(args: argparse.Namespace) -> dict[str, Any]:
    """Every member's manifest is the one the set lists, from the set's commit, and passes ``verify``."""
    set_path = Path(args.manifest).resolve()
    record = load_set(set_path)
    reports = {}
    for member in record["images"]:
        manifest_path = set_path.with_name(str(member["manifest"]))
        if "/" in str(member["manifest"]) or not manifest_path.is_file():
            raise ReleaseError(f"{member.get('manifest')} not found next to the release set")
        if sha256_file(manifest_path) != member["manifest_sha256"]:
            raise ReleaseError(f"{manifest_path.name} changed since the release set was written")
        if load_manifest(manifest_path)["commit"] != record["commit"]:
            raise ReleaseError(f"{manifest_path.name} is not from the release set's commit")
        member_args = argparse.Namespace(**{**vars(args), "manifest": str(manifest_path)})
        reports[member["image"]] = verify(member_args)
    return {"release_set": set_path.name, "commit": record["commit"], "verified": reports}


def timing(args: argparse.Namespace) -> dict[str, Any]:
    set_path = Path(args.manifest).resolve()
    record = load_set(set_path)
    for field, value in (
        ("transfer_seconds", args.transfer_seconds),
        ("recreate_seconds", args.recreate_seconds),
    ):
        if value is None:
            continue
        if value < 0:
            raise ReleaseError(f"--{field.replace('_', '-')} must not be negative")
        record["timings"][field] = round(value, 1)
    write_json_atomic(set_path, record)
    return {"timings": record["timings"]}


def bundle(args: argparse.Namespace) -> dict[str, Any]:
    """Age-sealed off-VM bundle of a verified release set. BLOCKED (exit 3) unless the approved age binary is named."""
    set_path = Path(args.manifest).resolve()
    record = load_set(set_path)
    age = tool_path(args.age, "age (bundle encryption, D-06)", "--age")
    if not args.recipients or not Path(args.recipients).is_file():
        raise ReleaseError("--recipients must be a public recipients file")
    if "AGE-SECRET-KEY-" in Path(args.recipients).read_text():
        raise ReleaseError(
            "the recipients file contains a private age key (public recipients only)"
        )
    verify_set(argparse.Namespace(manifest=str(set_path), load=False, allowed_signers=None, identity=None,
                                  allow_unscanned=False, expect_platform=record["platform"],
                                  require_supply_chain=args.require_supply_chain))  # fmt: skip
    files = {set_path.name: set_path}
    for member in record["images"]:
        manifest_path = set_path.with_name(member["manifest"])
        stem = stem_of(manifest_path)
        for file in (member["manifest"], member["archive"], f"{stem}.sha256", f"{stem}.supply-chain.json",
                     f"{stem}.sbom.cdx.json", f"{stem}.gitleaks.json", f"{manifest_path.name}.sig"):  # fmt: skip
            if set_path.with_name(file).is_file():
                files[file] = set_path.with_name(file)
    target = Path(args.out).resolve() if args.out else set_path.with_suffix(".bundle.tar.age")
    if target.exists():
        raise ReleaseError(f"{target.name} already exists (bundles are never overwritten)")
    # the tar streams into age: no plaintext copy of the images is written anywhere
    command = [age, "-R", args.recipients, "-o", str(target)]
    process = spawn(command, stdin=subprocess.PIPE)
    assert process.stdin is not None
    try:
        with tarfile.open(fileobj=process.stdin, mode="w|") as tar:
            for arcname, path in sorted(files.items()):
                tar.add(path, arcname=arcname, recursive=False)
        process.stdin.close()
    except OSError:
        process.kill()
    if process.wait() != 0 or not target.is_file():
        target.unlink(missing_ok=True)
        raise ReleaseError("age failed; no bundle written")
    digest = sha256_file(target)
    target.with_name(target.name + ".sha256").write_text(f"{digest}  {target.name}\n")
    record["bundle"] = {
        "file": target.name,
        "sha256": digest,
        "files": sorted(files),
        "age": tool_version(age, "--version"),
    }
    write_json_atomic(set_path, record)
    return {"bundle": target.name, "sha256": digest, "files": sorted(files)}


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        manifest = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise ReleaseError(f"manifest unreadable: {type(error).__name__}") from None
    if not isinstance(manifest, dict):
        raise ReleaseError("manifest is not a JSON object")
    required = ("format", "image", "commit", "platform", "image_id", "user", "archive",
                "archive_sha256", "dirty")  # fmt: skip
    missing = [key for key in required if key not in manifest]
    if missing:
        raise ReleaseError(f"manifest is missing {', '.join(missing)}")
    if manifest["format"] != FORMAT:
        raise ReleaseError(f"unknown manifest format {manifest['format']!r}")
    if not COMMIT.match(str(manifest["commit"])) or not IMAGE_ID.match(str(manifest["image_id"])):
        raise ReleaseError("manifest commit or image id is malformed")
    if manifest["image"] == "worker" and not re.fullmatch(
        r"[0-9a-f]{64}", str(manifest.get("worker_code_sha256"))
    ):
        raise ReleaseError("manifest worker_code_sha256 is missing or malformed")
    if "release" in manifest and (manifest["image"] != "api"
                                  or not RELEASE.fullmatch(str(manifest["release"]))):  # fmt: skip
        raise ReleaseError("manifest release is malformed")
    if "/" in manifest["archive"] or manifest["archive"].startswith("."):
        raise ReleaseError("manifest archive must be a plain file name")
    return dict(manifest)


def verify_signature(manifest_path: Path, allowed_signers: Path, identity: str) -> None:
    signature = manifest_path.with_name(manifest_path.name + ".sig")
    if not signature.is_file():
        raise ReleaseError(f"{signature.name} is missing (sign the manifest first)")
    keygen = shutil.which("ssh-keygen")
    if keygen is None:
        raise ReleaseError("ssh-keygen is not available")
    with open(manifest_path, "rb") as handle:
        result = subprocess.run([keygen, "-Y", "verify", "-f", str(allowed_signers),  # noqa: S603
                                 "-I", identity, "-n", SIGNATURE_NAMESPACE, "-s", str(signature)],
                                stdin=handle, capture_output=True, text=True, check=False)  # fmt: skip
    if result.returncode != 0:
        raise ReleaseError("manifest signature verification FAILED")


def verify(args: argparse.Namespace) -> dict[str, Any]:
    manifest_path = Path(args.manifest).resolve()
    manifest = load_manifest(manifest_path)
    if manifest["dirty"]:
        raise ReleaseError(
            "the manifest describes a build from uncommitted changes (not a release)"
        )
    if manifest["platform"] != args.expect_platform:
        raise ReleaseError(
            f"the archive is {manifest['platform']}, expected {args.expect_platform}"
        )
    if args.allowed_signers:
        if not args.identity:
            raise ReleaseError("--identity is required with --allowed-signers")
        verify_signature(manifest_path, Path(args.allowed_signers), args.identity)
    # OD-38 (2026-12-04): without --allowed-signers the manifest is not signature-checked; the SHA-256,
    # scan and platform checks below stay mandatory
    scan = manifest.get("scan")
    scanned = (isinstance(scan, dict) and scan.get("passed") is True
               and scan.get("image_id") == manifest["image_id"])  # fmt: skip
    if not scanned and not args.allow_unscanned:
        raise ReleaseError("the manifest records no passing scan of this image id "
                           "(build with --scan-with)")  # fmt: skip
    archive = manifest_path.with_name(manifest["archive"])
    if not archive.is_file():
        raise ReleaseError(f"{archive.name} not found next to the manifest")
    actual = sha256_file(archive)
    if actual != manifest["archive_sha256"]:
        raise ReleaseError(f"archive SHA-256 mismatch for {archive.name}")
    supply = check_supply_chain(manifest_path, manifest, required=args.require_supply_chain)
    report = {"archive": archive.name, "archive_sha256": actual, "signature": bool(args.allowed_signers),
              "scan": scan, "supply_chain": supply, "loaded": False}  # fmt: skip
    if args.load:
        run(["docker", "load", "-i", str(archive)])
        image = json.loads(run(["docker", "image", "inspect", manifest["image_id"]]))[0]
        expected_arch = manifest["platform"].split("/", 1)[1]
        problems = []
        if image.get("Id") != manifest["image_id"]:
            problems.append("image id")
        if image.get("Architecture") != expected_arch:
            problems.append(f"architecture {image.get('Architecture')}")
        if (image.get("Config") or {}).get("User") != manifest["user"]:
            problems.append(f"user {(image.get('Config') or {}).get('User')}")
        labels = (image.get("Config") or {}).get("Labels") or {}
        if (
            manifest["image"] in REVISION_LABELLED
            and labels.get("org.opencontainers.image.revision") != (manifest["commit"])
        ):
            problems.append("revision label")
        if (
            manifest["image"] == "worker"
            and labels.get(WORKER_CODE_LABEL) != manifest["worker_code_sha256"]
        ):
            problems.append("worker code label")
        if (
            "release" in manifest
            and labels.get("org.opencontainers.image.version") != manifest["release"]
        ):
            problems.append("release label")
        if problems:
            raise ReleaseError(f"loaded image does not match the manifest: {', '.join(problems)}")
        report.update(loaded=True, image_reference=manifest["image_id"])
    return report


def sign(args: argparse.Namespace) -> dict[str, Any]:
    keygen = shutil.which("ssh-keygen")
    if keygen is None:
        raise ReleaseError("ssh-keygen is not available")
    manifest = Path(args.manifest).resolve()
    load_manifest(manifest)
    signature = manifest.with_name(manifest.name + ".sig")
    if signature.exists():
        raise ReleaseError(f"{signature.name} already exists")
    run([keygen, "-Y", "sign", "-n", SIGNATURE_NAMESPACE, "-f", args.key, str(manifest)])
    return {"signature": signature.name}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    b.add_argument("--out", required=True)
    b.add_argument("--image", choices=sorted([*IMAGES, DASHBOARD]), default="api")
    b.add_argument("--npm-audit", action="store_true", help="dashboard: run npm audit in the web stage (registry)")
    b.add_argument("--platform", default="linux/amd64", choices=["linux/amd64", "linux/arm64"])
    sets = sub.add_parser("build-set")
    sets.add_argument(
        "--images", default=",".join(DEFAULT_SET), help="comma-separated, from one commit"
    )
    sets.add_argument("--platform", default="linux/amd64", choices=["linux/amd64", "linux/arm64"])
    sets.add_argument("--out", required=True, help="a fresh folder: archives are never overwritten")
    for p in (b, sets):
        p.add_argument("--postgres-image", help="digest-pinned PostgreSQL image (backup)")
        p.add_argument(
            "--caddy-image",
            help="digest-pinned Caddy image (edge; default: the pin in compose.yaml)",
        )
        p.add_argument("--release", help="API release identity, such as v03.5.0")
        p.add_argument("--allow-dirty", action="store_true")
        p.add_argument("--scan-with", help="path to the verified grype binary")
        p.add_argument("--grype-config", help="reviewed waivers as a grype config")
    a = sub.add_parser("attest")
    a.add_argument("--manifest", required=True)
    a.add_argument(
        "--from",
        dest="base",
        required=True,
        help="the previously deployed ref (gitleaks range start)",
    )
    a.add_argument("--syft", help="path to the approved syft binary (BLOCKED, exit 3, without it)")
    a.add_argument(
        "--gitleaks", help="path to the approved gitleaks binary (BLOCKED, exit 3, without it)"
    )
    vs = sub.add_parser("verify-set")
    ts = sub.add_parser("timing")
    ts.add_argument("--manifest", required=True)
    ts.add_argument("--transfer-seconds", type=float)
    ts.add_argument("--recreate-seconds", type=float)
    bd = sub.add_parser("bundle")
    bd.add_argument("--manifest", required=True)
    bd.add_argument("--age", help="path to the approved age binary (BLOCKED, exit 3, without it)")
    bd.add_argument("--recipients", help="public age recipients file")
    bd.add_argument("--out", help="bundle path (default: next to the release set)")
    bd.add_argument(
        "--require-supply-chain",
        action="store_true",
        help="refuse a set whose images lack the sidecar",
    )
    v = sub.add_parser("verify")
    for p in (v, vs):
        p.add_argument("--manifest", required=True)
        p.add_argument("--load", action="store_true")
        p.add_argument("--allowed-signers")
        p.add_argument("--identity")
        p.add_argument(
            "--allow-unsigned",
            action="store_true",
            help="accepted for compatibility; signing is optional (OD-38)",
        )
        p.add_argument("--allow-unscanned", action="store_true", help="never for the VM")
        p.add_argument("--require-supply-chain", action="store_true",
                       help="fail without the SBOM / gitleaks sidecar (default: check it if present, else WARNING)")  # fmt: skip
        p.add_argument(
            "--allow-no-supply-chain",
            action="store_true",
            help="accepted, no effect (compatibility)",
        )
        p.add_argument("--expect-platform", default="linux/amd64")
    s = sub.add_parser("sign")
    s.add_argument("--manifest", required=True)
    s.add_argument("--key", required=True)
    args = parser.parse_args(argv)
    try:
        handlers = {"build": build, "verify": verify, "sign": sign, "build-set": build_set, "attest": attest,
                    "verify-set": verify_set, "timing": timing, "bundle": bundle}  # fmt: skip
        result = handlers[args.command](args)
    except ReleaseError as error:
        label = "BLOCKED" if error.exit_code == Blocked.exit_code else "FAILED"
        print(f"release {args.command}: {label}: {error}", file=sys.stderr)
        return error.exit_code
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

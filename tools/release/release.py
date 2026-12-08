#!/usr/bin/env python3
"""Build and verify TECHI release images as checksum-verified archives (R5-B4).

Python standard library only (it also runs on the VM host). Nothing is pushed anywhere:

    python3 tools/release/release.py build  --out DIR [--image api|backup|worker|sandbox] [--platform linux/amd64]
                                            [--release VERSION] [--postgres-image REF] [--allow-dirty]
                                            [--scan-with GRYPE --grype-config FILE]
    python3 tools/release/release.py verify --manifest FILE [--load] [--expect-platform P]
                                            [--allowed-signers FILE --identity NAME]  (optional)
                                            [--allow-unscanned]  (never for the VM)
    python3 tools/release/release.py sign   --manifest FILE --key ~/.ssh/KEY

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
sandbox is a separate decision). The MT5 gateway image (``docker/mt5``) and the research validator are not built
here.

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
}  # fmt: skip
#: images whose Dockerfile labels org.opencontainers.image.revision with MAQ_BUILD_COMMIT (checked by verify --load)
REVISION_LABELLED = frozenset({"api", "worker", "sandbox"})
WORKER_CODE_LABEL = "org.techi.worker-code.sha256"


class ReleaseError(RuntimeError):
    pass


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


def build(args: argparse.Namespace) -> dict[str, Any]:
    spec = IMAGES[args.image]
    release = args.release
    if release is not None and (args.image != "api" or not RELEASE.fullmatch(release)):
        raise ReleaseError("--release requires an API image and a version such as v03.5.0")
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
    run([*command, "."], cwd=ROOT)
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
    report = {"archive": archive.name, "archive_sha256": actual,
              "signature": bool(args.allowed_signers), "scan": scan, "loaded": False}  # fmt: skip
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
    b.add_argument("--image", choices=sorted(IMAGES), default="api")
    b.add_argument("--platform", default="linux/amd64", choices=["linux/amd64", "linux/arm64"])
    b.add_argument("--postgres-image")
    b.add_argument("--release", help="API release identity, such as v03.5.0")
    b.add_argument("--allow-dirty", action="store_true")
    b.add_argument("--scan-with", help="path to the verified grype binary")
    b.add_argument("--grype-config", help="reviewed waivers as a grype config")
    v = sub.add_parser("verify")
    v.add_argument("--manifest", required=True)
    v.add_argument("--load", action="store_true")
    v.add_argument("--allowed-signers")
    v.add_argument("--identity")
    v.add_argument(
        "--allow-unsigned",
        action="store_true",
        help="accepted for compatibility; signing is optional (OD-38)",
    )
    v.add_argument("--allow-unscanned", action="store_true", help="never for the VM")
    v.add_argument("--expect-platform", default="linux/amd64")
    s = sub.add_parser("sign")
    s.add_argument("--manifest", required=True)
    s.add_argument("--key", required=True)
    args = parser.parse_args(argv)
    try:
        result = {"build": build, "verify": verify, "sign": sign}[args.command](args)
    except ReleaseError as error:
        print(f"release {args.command}: FAILED: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

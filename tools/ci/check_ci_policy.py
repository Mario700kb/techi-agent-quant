"""Supply-chain policy for CI workflows, Dockerfiles and Compose files (ADR-0015 §16).

    python tools/ci/check_ci_policy.py [repo-root]

Checks (each violation is listed; exit 1 if any):

* every ``uses:`` is a local action or pinned to a full 40-character commit SHA;
* every container image (workflow ``image:``, Dockerfile ``FROM``, Compose ``image:``) is pinned
  by ``@sha256:<64 hex>``; a Compose image may instead be a required variable
  (``${NAME:?message}``) so that an unverified image cannot start by default;
* workflows declare top-level ``permissions`` and never ``write-all``;
* ``actions/checkout`` always sets ``persist-credentials: false``;
* no ``pull_request_target`` trigger, no ``curl | sh`` installer, no Trivy, and no
  ``continue-on-error: true`` (a security gate must not be advisory).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import yaml

SHA_PIN = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
DIGEST_PIN = re.compile(r"@sha256:[0-9a-f]{64}$")
REQUIRED_VAR = re.compile(r"^\$\{[A-Z0-9_]+:\?[^}]+\}$")
PIPE_TO_SHELL = re.compile(r"(curl|wget)[^\n|]*\|\s*(sudo\s+)?(ba|z)?sh\b")
FROM_LINE = re.compile(r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", re.I | re.M)


def _walk(node: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        found.append(node)
        for value in node.values():
            found.extend(_walk(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_walk(value))
    return found


def check_workflow(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    errors: list[str] = []
    name = path.as_posix()
    if not isinstance(data, dict):
        return [f"{name}: not a YAML mapping"]
    triggers = data.get("on", data.get(True))  # PyYAML reads a bare `on` key as True
    if isinstance(triggers, dict) and "pull_request_target" in triggers:
        errors.append(f"{name}: pull_request_target is not allowed")
    permissions = data.get("permissions")
    if permissions is None:
        errors.append(f"{name}: top-level `permissions` missing")
    for node in _walk(data):
        if node.get("permissions") == "write-all":
            errors.append(f"{name}: permissions write-all")
        if node.get("continue-on-error") is True:
            errors.append(f"{name}: continue-on-error: true makes a gate advisory")
        uses = node.get("uses")
        if isinstance(uses, str) and not uses.startswith("./") and not SHA_PIN.match(uses):
            errors.append(f"{name}: `{uses}` is not pinned to a full commit SHA")
        if isinstance(uses, str) and uses.startswith("actions/checkout@"):
            if (node.get("with") or {}).get("persist-credentials") is not False:
                errors.append(f"{name}: actions/checkout without persist-credentials: false")
        image = node.get("image")
        if isinstance(image, str) and not DIGEST_PIN.search(image):
            errors.append(f"{name}: image `{image}` is not pinned by digest")
        container = node.get("container")
        if isinstance(container, str) and not DIGEST_PIN.search(container):
            errors.append(f"{name}: container `{container}` is not pinned by digest")
    if PIPE_TO_SHELL.search(text):
        errors.append(f"{name}: piping a download into a shell is not allowed")
    if re.search(r"\btrivy\b", text, re.I):
        errors.append(f"{name}: Trivy is not used (DEPENDENCY_REVIEW T4-alt)")
    return errors


ARG_LINE = re.compile(r"^\s*ARG\s+([A-Za-z_][A-Za-z0-9_]*)(?:=(\S+))?\s*$", re.M)
ARG_REF = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$")


def check_dockerfile(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []
    stages: set[str] = set()
    defaults = {m.group(1): m.group(2) for m in ARG_LINE.finditer(text)}
    for match in FROM_LINE.finditer(text):
        image, alias = match.group(1), match.group(2)
        ref = ARG_REF.match(image)
        if ref:
            # FROM ${ARG}: the ARG's default must be digest-pinned, or have no default at all
            # (the build then fails unless the operator supplies a verified image).
            name = ref.group(1)
            if name not in defaults:
                errors.append(f"{path.as_posix()}: FROM {image} uses an undeclared ARG")
                continue
            if defaults[name] is None:
                if alias:
                    stages.add(alias.lower())
                continue
            image = defaults[name] or image
        if image.lower() in stages or image == "scratch":
            pass
        elif not DIGEST_PIN.search(image):
            errors.append(f"{path.as_posix()}: FROM {image} is not pinned by digest")
        if alias:
            stages.add(alias.lower())
    if PIPE_TO_SHELL.search(text):
        errors.append(f"{path.as_posix()}: piping a download into a shell is not allowed")
    return errors


class ComposeLoader(yaml.SafeLoader):
    """Safe YAML plus Compose's merge tags ``!reset`` / ``!override`` (Compose >= 2.24)."""


def _reset(loader: yaml.SafeLoader, node: yaml.Node) -> None:
    return None  # the attribute is removed from the merged service


def _override(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_scalar(node)  # type: ignore[arg-type]


ComposeLoader.add_constructor("!reset", _reset)
ComposeLoader.add_constructor("!override", _override)


def load_compose(path: Path) -> dict[str, Any]:
    data = yaml.load(path.read_text(encoding="utf-8"), Loader=ComposeLoader)  # noqa: S506
    return data if isinstance(data, dict) else {}


def check_compose(path: Path) -> list[str]:
    data = load_compose(path)
    errors: list[str] = []
    services = data.get("services") or {}
    # Images built from this repository by a service in the same file are never pulled.
    built = {spec.get("image") for spec in services.values() if spec and spec.get("build")}
    for service, spec in services.items():
        image = (spec or {}).get("image")
        if image is None or image in built:
            continue
        if not (DIGEST_PIN.search(image) or REQUIRED_VAR.match(image)):
            errors.append(
                f"{path.as_posix()}: service {service} image `{image}` is neither digest-pinned "
                "nor a required ${VAR:?...}"
            )
        if (spec or {}).get("privileged"):
            errors.append(f"{path.as_posix()}: service {service} is privileged")
    return errors


def check_repository(root: Path) -> list[str]:
    errors: list[str] = []
    for path in sorted((root / ".github" / "workflows").glob("*.y*ml")):
        errors.extend(check_workflow(path))
    for path in sorted(root.glob("docker/**/Dockerfile*")) + sorted(root.glob("Dockerfile*")):
        errors.extend(check_dockerfile(path))
    for path in sorted(root.glob("compose*.y*ml")):
        errors.extend(check_compose(path))
    return errors


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0]) if args else Path.cwd()
    errors = check_repository(root)
    for error in errors:
        print(error, file=sys.stderr)
    print(f"CI supply-chain policy: {len(errors)} violation(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""IRE-3: the ``ea_build`` job, the MQL5 compile of record in the isolated EA lab (A3).

    python -m research_engine.ea_build --job job.json --store DIR --lab-template DIR --out DIR [--execute]

The lab is the existing one, never a new download:

* image ``techi-mt5:89107cf6f57f`` = ``LAB_IMAGE`` (the v03.4.8 mt5-gateway image, Wine 11.21; the MT5 terminal is
  NOT in it);
* the EA lab Wine prefix copied read-only from the production host's ``/srv/techi/ea-lab`` (operator approval
  2026-12-01): MetaEditor build 6328 (``METAEDITOR_SHA256``), never logged in (no ``accounts.dat``, no
  ``common.ini``, no price history). It is never the production MT5 volume.

**One build:**

1. **Source tree.** A registered source tree (``store/ea_sources/<tree sha256>.zip``, MQL5 sources only: ``.mq5`` /
   ``.mqh``) is checked against the job's ``source_tree``.
2. **Scratch copy.** The template is copied into a fresh scratch directory. Every TECHI-owned folder of the template
   (``Techi*`` under Experts, Include and Scripts) is removed, so that no stale include can leak into the build, and
   the tree is written.
3. **Compile.** ``compile.sh`` (the recorded lab script, ``COMPILE_SCRIPT_SHA256``) runs MetaEditor in the lab
   container with ``--network none --read-only --cap-drop ALL --security-opt no-new-privileges``, a non-root user,
   limits and the script mounted read-only.
4. **Result.** The result ``techi-ea-build/1`` names the source tree, the entry, the toolchain (MetaEditor sha256 +
   build, image digest, script sha256, stock include digest), the EX5 sha256 / size and the compiler verdict.
   ``built`` needs ``0 errors, 0 warnings`` and an EX5. The scratch copy is deleted.
5. **Allow-list.** An EX5 enters ``config/research/ex5_allowlist.json`` only by a reviewed change (``--print-entry``
   shows the entry); nothing here writes the allow-list.

**Identity, not reproducibility** (revised IRE-3 criterion, operator 2026-12-01). The 2026-12-01 lab rebuild of the
recorded 2026-11-26 source gave another EX5 (docs/evidence/ire3/IRE3_LAB_REBUILD.json): binary reproducibility is NOT
MET, and the cause is not established. An EX5 of record is the sha256 of the build that produced it, bound to its
source tree and toolchain. A build result never authorizes its EX5 (``authorization: none``): it needs its own
functional acceptance and a reviewed allow-list entry, and it never replaces an approved binary.

No market data, account, key or network is involved. MetaEditor runs only on an x86-64 host: under arm64 emulation
(Rosetta) MetaEditor64 crashes ("unexpected trap"), which is reported as ``lab_failed``, never as a build result.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from maq_api.research import jobs

FORMAT: Final = "techi-ea-build/1"
TREE_FORMAT: Final = "techi-ea-source/1"
LAB_IMAGE: Final = "sha256:33b6eb90b62897a00b030be56838ab20c701951f8b2e1dd8237bd3044e745996"
LAB_IMAGE_TAG: Final = "techi-mt5:89107cf6f57f"
METAEDITOR_BUILD: Final = 6328
METAEDITOR_SHA256: Final = "2fafc20ed04ccf537fb4fde6952d055c82e08dae72d7fcf32822650a7ca8861c"
COMPILE_SCRIPT: Final = Path(__file__).with_name("ea_lab") / "compile.sh"
COMPILE_SCRIPT_SHA256: Final = "d5260bfc3717defd529cf6ca78e49197ea23af092f846b75ded89fa4c5dfbeae"
TERMINAL_DIR: Final = ("prefix", "drive_c", "Program Files", "MetaTrader 5")
SOURCE_PATH = re.compile(
    r"(Experts|Include|Scripts|Indicators|Libraries)/([A-Za-z0-9_.-]+/){0,4}[A-Za-z0-9_.-]+\.(mq5|mqh)"
)
FORBIDDEN_IN_TEMPLATE: Final = ("accounts.dat", "common.ini")
LIMITS: Final = ("--cpus", "2", "--memory", "3g", "--pids-limit", "256")
RESULT = re.compile(r"Result:\s*(\d+)\s+errors?,\s*(\d+)\s+warnings?")
Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


class BuildError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _file_sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# ---------------------------------------------------------------------------- source trees
def tree_digest(files: Mapping[str, bytes]) -> str:
    """The ``source_tree`` of a job: sha256 of the canonical {path: sha256} map (independent of the archive)."""
    for path in files:
        if not SOURCE_PATH.fullmatch(path) or ".." in path.split("/"):
            raise BuildError(
                "invalid_source",
                f"{path}: MQL5 sources only (.mq5 / .mqh under Experts, Include, ...)",
            )
    return sha256(
        canonical(
            {"format": TREE_FORMAT, "files": {p: sha256(d) for p, d in sorted(files.items())}}
        )
    )


def pack_tree(files: Mapping[str, bytes]) -> bytes:
    tree_digest(files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, files[name])
    return out.getvalue()


def read_tree(data: bytes) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if len(archive.infolist()) > 512:
            raise BuildError("invalid_source", "too many files")
        for info in archive.infolist():
            if info.is_dir():
                continue
            if info.filename in files or info.file_size > 4 * 1024 * 1024:
                raise BuildError("invalid_source", info.filename)
            files[info.filename] = archive.read(info)
    tree_digest(files)
    return files


def source_tree_from_dir(mql5: Path, roots: Sequence[str]) -> dict[str, bytes]:
    """Collect a tree from an MQL5 folder: the given roots (files or folders relative to MQL5), sources only."""
    files: dict[str, bytes] = {}
    for root in roots:
        base = mql5 / root
        paths = (
            [base]
            if base.is_file()
            else sorted(p for p in base.rglob("*") if p.suffix in (".mq5", ".mqh"))
        )
        for path in paths:
            files[path.relative_to(mql5).as_posix()] = path.read_bytes()
    return files


# ---------------------------------------------------------------------------- lab
def check_template(template: Path) -> dict[str, str]:
    """The lab template must be the recorded MetaEditor 6328 prefix, never logged in; returns the toolchain."""
    terminal = template.joinpath(*TERMINAL_DIR)
    editor = terminal / "MetaEditor64.exe"
    if not editor.is_file():
        raise BuildError("lab_missing", f"no MetaEditor64.exe under {terminal}")
    if _file_sha(editor) != METAEDITOR_SHA256:
        raise BuildError("lab_mismatch", "MetaEditor64.exe is not the recorded build 6328 binary")
    for name in FORBIDDEN_IN_TEMPLATE:
        if any(template.rglob(name)):
            raise BuildError("lab_refused", f"the template holds {name} (account state)")
    if (terminal / "bases").exists():
        raise BuildError("lab_refused", "the template holds price history (bases/)")
    if sha256(COMPILE_SCRIPT.read_bytes()) != COMPILE_SCRIPT_SHA256:
        raise BuildError("lab_mismatch", "compile.sh is not the recorded lab script")
    return {
        "metaeditor_sha256": METAEDITOR_SHA256,
        "stock_include": _stock_include(terminal / "MQL5" / "Include"),
    }


def _stock_include(include: Path) -> str:
    """Digest of the MetaQuotes standard library the compile uses (TECHI folders excluded)."""
    files = {
        p.relative_to(include).as_posix(): _file_sha(p)
        for p in sorted(include.rglob("*"))
        if p.is_file() and not p.relative_to(include).parts[0].startswith("Techi")
    }
    return sha256(canonical(files))


def prepare_scratch(template: Path, scratch: Path, files: Mapping[str, bytes]) -> Path:
    """Fresh copy of the template; TECHI folders removed; the source tree written. Returns the MQL5 folder."""
    shutil.copytree(template, scratch / "home", symlinks=True)
    (scratch / "home" / "out").mkdir(exist_ok=True)
    mql5 = (scratch / "home").joinpath(*TERMINAL_DIR, "MQL5")
    for top in ("Experts", "Include", "Scripts"):
        for stale in (mql5 / top).glob("Techi*"):
            shutil.rmtree(stale) if stale.is_dir() else stale.unlink()
    for rel, data in files.items():
        target = mql5 / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return mql5


def compile_command(
    home: Path, script_dir: Path, entry: str, image: str = LAB_IMAGE_TAG
) -> list[str]:
    if not SOURCE_PATH.fullmatch(entry) or not entry.endswith(".mq5"):
        raise BuildError("invalid_entry", entry)
    return ["docker", "run", "--rm", "--platform", "linux/amd64", "--network", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", *LIMITS, "--user", "10003:10003",
            "--tmpfs", "/tmp:size=256m,mode=1777",  # noqa: S108 - a tmpfs inside the container
            "-v", f"{home}:/var/lib/techi-mt5", "-v", f"{script_dir}:/ro:ro",
            "--entrypoint", "/bin/sh", image, "/ro/compile.sh", entry]  # fmt: skip


def _run(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(args), capture_output=True, text=True, check=False, timeout=1800)  # noqa: S603


def _image_id(image: str, run: Runner) -> str:
    completed = run(["docker", "image", "inspect", image, "--format", "{{.Id}}"])
    return completed.stdout.strip()


def _entry_path(files: Mapping[str, bytes], entry: str) -> str:
    matches = [p for p in files if p.startswith("Experts/") and p.rsplit("/", 1)[-1] == entry]
    if len(matches) != 1:
        raise BuildError(
            "invalid_entry", f"{entry} must name exactly one .mq5 under Experts in the tree"
        )
    return matches[0]


def build(job: jobs.EaBuildJob, store: Path, template: Path, *, run: Runner = _run,
          scratch_root: Path | None = None) -> dict[str, Any]:  # fmt: skip
    """Run one ea_build job; returns the ``techi-ea-build/1`` document with its ``result_sha256``."""
    archive = store / "ea_sources" / f"{job.source_tree}.zip"
    if not archive.is_file() or archive.is_symlink():
        raise BuildError("missing_input", f"ea_sources/{job.source_tree}.zip")
    files = read_tree(archive.read_bytes())
    if tree_digest(files) != job.source_tree:
        raise BuildError("input_hash_mismatch", "the source tree does not match the job")
    entry = _entry_path(files, job.entry)
    toolchain = check_template(template)
    image_id = _image_id(LAB_IMAGE_TAG, run)
    if image_id != LAB_IMAGE:
        raise BuildError(
            "lab_mismatch", f"{LAB_IMAGE_TAG} is {image_id or 'absent'}, expected {LAB_IMAGE}"
        )
    with tempfile.TemporaryDirectory(prefix="techi-ea-build-", dir=scratch_root) as tmp:
        scratch = Path(tmp)
        mql5 = prepare_scratch(template, scratch, files)
        completed = run(compile_command(scratch / "home", COMPILE_SCRIPT.parent, entry))
        out = scratch / "home" / "out"
        rc_text = (out / "compile.rc").read_text() if (out / "compile.rc").is_file() else ""
        log = (out / "compile.log").read_bytes() if (out / "compile.log").is_file() else b""
        ex5_path = mql5 / (entry[: -len(".mq5")] + ".ex5")
        ex5 = ex5_path.read_bytes() if ex5_path.is_file() else None
    if completed.returncode != 0 or "metaeditor rc=" not in rc_text:
        raise BuildError(
            "lab_failed", f"container rc={completed.returncode} {completed.stderr[-200:]}"
        )
    verdict = RESULT.search(log.decode("utf-8", errors="replace"))
    errors, warnings = (int(verdict[1]), int(verdict[2])) if verdict else (None, None)
    rc = re.search(r"rc=(\d+)", rc_text)
    if ex5 is None and errors is None:
        raise BuildError("lab_failed", f"MetaEditor produced no log and no EX5 ({rc_text.strip()})")
    built = ex5 is not None and errors == 0 and warnings == 0
    result = {
        "format": FORMAT, "status": "built" if built else "failed", "job_sha256": jobs.spec_sha256(job),
        "source_tree": job.source_tree, "entry": entry, "metaeditor_build": METAEDITOR_BUILD,
        "metaeditor_rc": int(rc[1]) if rc else None, "errors": errors, "warnings": warnings,
        "toolchain": {**toolchain, "image": LAB_IMAGE, "compile_script_sha256": COMPILE_SCRIPT_SHA256},
        "network": "none", "log_sha256": sha256(log), "authorization": "none",
        "ex5": {"name": ex5_path.name, "sha256": sha256(ex5), "bytes": len(ex5)} if ex5 is not None else None,
    }  # fmt: skip
    return {
        "result": result,
        "result_sha256": sha256(canonical(result)),
        "log": log.decode("utf-8", "replace"),
    }


def allowlist_entry(
    document: Mapping[str, Any], *, role: str, source_rev: str, recorded: str
) -> dict[str, Any]:
    """The reviewed allow-list entry for a ``built`` result (printed, never written by the builder)."""
    result = document["result"]
    if result["status"] != "built":
        raise BuildError("not_built", "only a 0 errors / 0 warnings build enters the allow-list")
    return {"ex5_sha256": result["ex5"]["sha256"], "name": result["ex5"]["name"], "role": role,
            "source_rev": source_rev, "source_tree": result["source_tree"],
            "compiler": {"metaeditor_build": METAEDITOR_BUILD, "metaeditor_sha256": METAEDITOR_SHA256,
                         "image": LAB_IMAGE},
            "recorded": recorded, "evidence": f"techi-ea-build/1 result {document['result_sha256']}"}  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ea-build", description=__doc__.split("\n\n")[0])
    parser.add_argument("--job", required=True, type=Path)
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--lab-template", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--scratch-root", type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        job = jobs.parse_spec(json.loads(args.job.read_bytes()))
        if not isinstance(job, jobs.EaBuildJob):
            raise BuildError("invalid_job", "not an ea_build job")
        if not args.execute:
            toolchain = check_template(args.lab_template)
            print(
                json.dumps({"dry_run": True, "job": jobs.spec_sha256(job), "toolchain": toolchain})
            )
            return 0
        document = build(job, args.store, args.lab_template, scratch_root=args.scratch_root)
    except (BuildError, jobs.JobError) as error:
        print(
            json.dumps({"refused": getattr(error, "code", "invalid"), "detail": str(error)}),
            file=sys.stderr,
        )
        return 3
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{document['result_sha256']}.json").write_bytes(canonical(document["result"]))
    (args.out / f"{document['result_sha256']}.log").write_text(document["log"])
    print(json.dumps(document["result"], indent=1))
    return 0 if document["result"]["status"] == "built" else 3


if __name__ == "__main__":
    sys.exit(main())

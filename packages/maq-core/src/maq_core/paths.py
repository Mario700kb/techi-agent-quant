"""Where the project's runtime files live, independent of the current directory.

Relative paths such as ``logs/kill_switch.json`` used to resolve against the
working directory, so ``maq kill-switch engage`` started from another folder
wrote a file the running loop never read. Every runtime path now resolves
against one project root:

1. ``$MAQ_HOME`` if set;
2. otherwise the checkout this package was installed from (editable/workspace
   installs: the directory holding ``config/execution_config.yaml``);
3. otherwise the nearest parent of the working directory holding it;
4. otherwise the working directory.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

HOME_ENV = "MAQ_HOME"
_MARKER = Path("config") / "execution_config.yaml"


def _has_marker(path: Path) -> bool:
    return (path / _MARKER).is_file()


def project_root(environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    if env.get(HOME_ENV):
        return Path(env[HOME_ENV]).expanduser().resolve()
    for parent in Path(__file__).resolve().parents:
        if _has_marker(parent):
            return parent
    cwd = Path.cwd().resolve()
    for candidate in (cwd, *cwd.parents):
        if _has_marker(candidate):
            return candidate
    return cwd


def resolve(path: Path | str, environ: Mapping[str, str] | None = None) -> Path:
    """``path`` as an absolute path; relative paths are taken from the project root."""
    candidate = Path(path).expanduser()
    if candidate.is_absolute():
        return candidate
    return project_root(environ) / candidate

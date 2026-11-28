"""What is actually running, and where: build metadata and the deployment topology.

Build metadata is captured **once at start-up** -- the commit the running
process was started from -- and compared with the checkout's current HEAD on
request, so a ``git pull`` without a restart shows up as drift instead of a
misleading commit. Sources, in order: ``git`` in the project root, then
``MAQ_BUILD_COMMIT`` / ``MAQ_BUILD_BRANCH`` (a copied release without
``.git``). Nothing is invented: what cannot be read is ``None`` and the
dashboard shows UNKNOWN.

The topology is detected from facts, not assumed:

* ``single_host`` -- the gateway URL is loopback and the gateway reports the
  same OS as this API (everything on one Windows machine).
* ``split`` -- the gateway is reached over Tailscale (an address of another
  node), or through a loopback tunnel from a different OS.
* ``unknown`` -- the gateway is reached over a private network (HTTP or HTTPS,
  an IP or a host name such as a Compose service). The transport says nothing
  about where the gateway runs: a container beside the API and another machine
  look the same (review P-01, 2026-11-25), and the gateway's OS does not help
  either (MT5 under Wine reports Windows on a Linux host).
* ``backend_only`` -- no gateway configured.

``MAQ_DEPLOYMENT_TOPOLOGY`` (the operator's configuration) decides the kind when
the evidence is ``unknown``; it overrides the evidence otherwise, and only a real
contradiction with the evidence is reported as a warning. Without the setting an
``unknown`` topology is reported as such, with a warning that names the setting.
"""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from maq_api import __version__
from maq_api.services.endpoint import EndpointCheck
from maq_api.settings import ApiSettings

UNKNOWN = "UNKNOWN"
_SHA = re.compile(r"^[0-9a-f]{7,64}$")
_BRANCH = re.compile(r"^[A-Za-z0-9._/\-]{1,200}$")
_RELEASE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+(?:[-.][A-Za-z0-9]+)*$")


@dataclass(frozen=True)
class BuildInfo:
    version: str  # package version of maq-api
    commit: str | None  # full SHA of the commit the process started from
    branch: str | None
    dirty: bool | None  # tracked files modified at start-up
    commit_time: datetime | None
    source: str  # git | env | unknown
    captured_at: datetime
    release: str | None = None

    @property
    def short_commit(self) -> str | None:
        return self.commit[:12] if self.commit else None

    @property
    def build(self) -> str:
        """``0.1.0+g07ac36e2a1b3`` (``.dirty`` when modified), ``0.1.0+unknown`` without git."""
        if not self.commit:
            return f"{self.version}+unknown"
        return f"{self.version}+g{self.short_commit}{'.dirty' if self.dirty else ''}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "build": self.build,
            "commit": self.commit,
            "short_commit": self.short_commit,
            "branch": self.branch,
            "dirty": self.dirty,
            "commit_time": self.commit_time.isoformat() if self.commit_time else None,
            "source": self.source,
        }


def _git(root: Path, *args: str) -> str | None:
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":  # no console window flashing up from a service
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    git = shutil.which("git")  # an absolute path, or no git call at all
    if git is None:
        return None
    try:
        # Fixed argv, no shell, no user input: read-only `git` metadata queries.
        out = subprocess.run(  # noqa: S603
            [git, *args], cwd=root, capture_output=True, text=True, timeout=3, check=False,
            stdin=subprocess.DEVNULL, **kwargs,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return str(out.stdout).strip()


def read_build_info(root: Path, settings: ApiSettings | None = None) -> BuildInfo:
    now = datetime.now(UTC)
    commit = _git(root, "rev-parse", "HEAD")
    if commit and _SHA.match(commit):
        branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
        status = _git(root, "status", "--porcelain", "--untracked-files=no")
        stamp = _git(root, "show", "-s", "--format=%cI", "HEAD")
        try:
            when = datetime.fromisoformat(stamp).astimezone(UTC) if stamp else None
        except ValueError:
            when = None
        return BuildInfo(
            version=__version__,
            commit=commit,
            branch=(branch if branch and branch != "HEAD" and _BRANCH.match(branch) else None),
            dirty=None if status is None else bool(status),
            commit_time=when,
            source="git",
            captured_at=now,
        )
    env_commit = (settings.build_commit or "").strip().lower() if settings else ""
    if env_commit and _SHA.match(env_commit):
        env_branch = settings.build_branch if settings else None
        release = settings.build_release if settings else None
        return BuildInfo(
            version=__version__,
            commit=env_commit,
            branch=env_branch if env_branch and _BRANCH.match(env_branch) else None,
            dirty=None,
            commit_time=None,
            source="env",
            captured_at=now,
            release=release if release and _RELEASE.fullmatch(release) else None,
        )
    return BuildInfo(__version__, None, None, None, None, "unknown", now)


class HeadWatcher:
    """The checkout's current HEAD, re-read at most every ``ttl`` seconds."""

    def __init__(self, root: Path, ttl: float = 30.0) -> None:
        self.root, self.ttl = root, ttl
        self._value: str | None = None
        self._read_at = 0.0

    def current(self) -> str | None:
        if time.monotonic() - self._read_at > self.ttl:
            value = _git(self.root, "rev-parse", "HEAD")
            self._value = value if value and _SHA.match(value) else None
            self._read_at = time.monotonic()
        return self._value


# --------------------------------------------------------------------------- topology
def _host_port(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url)
    if not parts.hostname:
        return None
    return f"{parts.hostname}:{parts.port or (443 if parts.scheme == 'https' else 80)}"


def detect_topology(
    settings: ApiSettings,
    *,
    endpoint: EndpointCheck | None,
    gateway_configured: bool,
    gateway_platform: str | None,
    gateway_reachable: bool | None,
    backend_platform: str | None = None,
) -> dict[str, Any]:
    """The deployment as the evidence shows it (see the module docstring)."""
    here = backend_platform or platform.system() or "unknown"
    warnings: list[str] = []
    transport = endpoint.transport if endpoint else None
    detected: str
    link: str | None
    if not gateway_configured:
        detected, link = "backend_only", None
    elif transport == "loopback":
        if gateway_platform and gateway_platform != here:
            detected, link = "split", "loopback tunnel (SSH or port forward)"
        else:
            detected, link = "single_host", "loopback (same machine)"
            if gateway_platform is None:
                warnings.append(
                    "the gateway has not reported its OS yet; same machine is assumed from the "
                    "loopback URL"
                )
    elif transport == "tailscale":
        detected, link = "split", "Tailscale (WireGuard-encrypted)"
    elif transport in ("private_http", "https"):
        # P-01: HTTP/HTTPS on a private network does not show where the gateway runs.
        detected = "unknown"
        link = {"private_http": "plain HTTP on a private network", "https": "HTTPS"}[transport]
    elif endpoint is not None and not endpoint.ok:
        detected, link = "backend_only", None
        warnings.append(f"gateway URL refused: {endpoint.detail}")
    else:  # an injected broker (tests) or an unclassified URL
        detected, link = "single_host", "in-process broker"
    kind = settings.topology_override or detected
    if settings.topology_override and detected not in ("unknown", settings.topology_override):
        warnings.append(
            f"MAQ_DEPLOYMENT_TOPOLOGY={settings.topology_override} but the evidence says {detected}"
        )
    if kind == "unknown":
        warnings.append(
            "the gateway URL does not show whether the gateway runs on this machine; "
            "set MAQ_DEPLOYMENT_TOPOLOGY to single_host or split"
        )
    dashboard_served_by = (
        "maq-api (built dashboard)"
        if settings.static_dir
        else "separate web server (e.g. Vite dev server proxying /api)"
    )
    nodes = [
        {"role": "mt5_terminal", "label": "MT5 terminal", "platform": gateway_platform,
         "location": "with the gateway (MetaTrader5 IPC)" if gateway_configured else None},
        {"role": "gateway", "label": "MT5 gateway", "platform": gateway_platform,
         "address": _host_port(settings.gateway_url) if gateway_configured else None,
         "reachable": gateway_reachable,
         "location": None if not gateway_configured else
         ("this machine" if kind == "single_host" else "unknown" if kind == "unknown"
          else "another machine" if transport != "loopback" else "behind a tunnel")},
        {"role": "backend", "label": "Backend API", "platform": here,
         "address": f"{settings.host}:{settings.port}", "location": "this machine"},
        {"role": "dashboard", "label": "Dashboard", "platform": None, "address": None,
         "location": dashboard_served_by},
    ]  # fmt: skip
    return {
        "kind": kind,
        "detected": detected,
        "override": settings.topology_override,
        "backend_platform": here,
        "gateway_platform": gateway_platform,
        "gateway_link": link,
        "gateway_transport": transport,
        "nodes": nodes,
        "warnings": warnings,
    }

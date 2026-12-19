"""Phase 2.5: build metadata, deployment topology, provider readiness and migration 0003."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import text

from maq_api.db.models import Agent
from maq_api.db.session import Database, alembic_config
from maq_api.services.agent_probe import AgentProber
from maq_api.services.endpoint import check_gateway_url
from maq_api.services.runtime import HeadWatcher, detect_topology, read_build_info
from maq_api.settings import ApiSettings
from maq_core.config import load_config

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def git(root: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def init_repo(root: Path) -> str:
    git(root, "init", "-q", "-b", "techi/test-branch")
    git(root, "config", "user.email", "ci@example.invalid")
    git(root, "config", "user.name", "CI")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "add", "config")
    git(root, "commit", "-q", "-m", "init")
    return git(root, "rev-parse", "HEAD")


# =========================================================================== build metadata
class TestBuildInfo:
    @needs_git
    def test_reads_the_running_commit_and_detects_drift(
        self, project: Path, make_client: Callable[..., TestClient]
    ) -> None:
        sha = init_repo(project)
        client = make_client()
        health = client.get("/api/v1/health").json()
        assert health["build"]["commit"] == sha and health["build"]["source"] == "git"
        assert health["build"]["branch"] == "techi/test-branch"
        assert health["build"]["dirty"] is False
        assert health["git_commit"] == sha[:12]
        assert health["build"]["build"] == f"0.1.0+g{sha[:12]}"
        assert health["restart_required"] is False
        # Pull a new commit without restarting: the dashboard must not claim the new one runs.
        (project / "config" / "extra.txt").write_text("x", encoding="utf-8")
        git(project, "add", "config/extra.txt")
        git(project, "commit", "-q", "-m", "next")
        client.app.state.context.head.ttl = 0  # type: ignore[attr-defined]
        runtime = client.get("/api/v1/runtime").json()
        assert runtime["build"]["commit"] == sha  # still the commit the process started from
        assert runtime["checkout_commit"] == git(project, "rev-parse", "HEAD")[:12]
        assert runtime["restart_required"] is True

    @needs_git
    def test_dirty_checkout(self, project: Path) -> None:
        init_repo(project)
        (project / "config" / "risk_config.yaml").write_text("changed: true\n", encoding="utf-8")
        assert read_build_info(project).dirty is True
        assert read_build_info(project).build.endswith(".dirty")

    def test_without_git_metadata_is_unknown_not_invented(
        self, tmp_path: Path, make_client: Callable[..., TestClient]
    ) -> None:
        info = read_build_info(tmp_path)
        assert info.commit is None and info.source == "unknown" and info.build == "0.1.0+unknown"
        health = make_client().get("/api/v1/health").json()
        assert health["git_commit"] is None and health["build"]["commit"] is None
        assert health["restart_required"] is None

    def test_release_without_git_uses_the_environment(self, tmp_path: Path) -> None:
        settings = replace(ApiSettings.from_env({"MAQ_HOME": str(tmp_path)}),
                           build_commit="ABCDEF1234567", build_branch="techi/development")  # fmt: skip
        info = read_build_info(tmp_path, settings)
        assert info.source == "env" and info.commit == "abcdef1234567"
        assert info.branch == "techi/development"
        bad = replace(settings, build_commit="not-a-sha")
        assert read_build_info(tmp_path, bad).commit is None

    def test_head_watcher_caches(self, tmp_path: Path) -> None:
        watcher = HeadWatcher(tmp_path, ttl=3600)
        assert watcher.current() is None and watcher.current() is None


# =========================================================================== topology
class TestTopology:
    def settings(self, url: str | None, **extra: Any) -> ApiSettings:
        env = {"MAQ_HOME": "/tmp/x", **({"MAQ_GATEWAY_URL": url} if url else {})}
        return replace(ApiSettings.from_env(env), **extra)

    def detect(
        self, url: str | None, gateway_os: str | None, here: str, **extra: Any
    ) -> dict[str, Any]:
        settings = self.settings(url, **extra)
        return detect_topology(settings, endpoint=check_gateway_url(url) if url else None,
                               gateway_configured=url is not None, gateway_platform=gateway_os,
                               gateway_reachable=True, backend_platform=here)  # fmt: skip

    def test_all_on_one_windows_machine(self) -> None:
        topo = self.detect("http://127.0.0.1:8765", "Windows", "Windows")
        assert topo["kind"] == "single_host" and topo["gateway_link"].startswith("loopback")
        roles = {n["role"]: n for n in topo["nodes"]}
        assert (
            roles["backend"]["platform"] == "Windows"
            and roles["gateway"]["location"] == "this machine"
        )

    def test_mac_backend_with_a_private_windows_gateway(self) -> None:
        topo = self.detect("http://100.101.102.103:8765", "Windows", "Darwin")
        assert topo["kind"] == "split" and "Tailscale" in topo["gateway_link"]
        assert {n["role"]: n for n in topo["nodes"]}["gateway"]["location"] == "another machine"

    def test_loopback_tunnel_from_another_os_is_split(self) -> None:
        topo = self.detect("http://127.0.0.1:8765", "Windows", "Darwin")
        assert topo["kind"] == "split" and "tunnel" in topo["gateway_link"]

    def test_not_configured_and_override(self) -> None:
        assert self.detect(None, None, "Windows")["kind"] == "backend_only"
        forced = self.detect(
            "http://127.0.0.1:8765", "Windows", "Windows", topology_override="split"
        )
        assert forced["kind"] == "split" and forced["detected"] == "single_host"
        assert forced["warnings"]

    # P-01 (2026-11-25): the transport alone never decides where the gateway runs.
    def test_single_host_https_compose_service_is_not_a_false_split(self) -> None:
        # production: api and MT5/Wine containers on one VM, gateway at https://mt5:8765
        topo = self.detect("https://mt5:8765", "Windows", "Linux", topology_override="single_host")
        assert topo["detected"] == "unknown" and topo["kind"] == "single_host"
        assert topo["warnings"] == [] and topo["gateway_link"] == "HTTPS"
        assert {n["role"]: n for n in topo["nodes"]}["gateway"]["location"] == "this machine"

    def test_single_host_http_private_ip_with_configuration(self) -> None:
        topo = self.detect(
            "http://172.20.0.5:8765", "Windows", "Linux", topology_override="single_host"
        )
        assert (
            topo["detected"] == "unknown"
            and topo["kind"] == "single_host"
            and topo["warnings"] == []
        )

    def test_split_host_https_with_configuration(self) -> None:
        topo = self.detect("https://10.5.50.20:8765", "Windows", "Linux", topology_override="split")
        assert topo["kind"] == "split" and topo["warnings"] == []
        assert {n["role"]: n for n in topo["nodes"]}["gateway"]["location"] == "another machine"

    def test_unknown_topology_without_configuration_is_reported(self) -> None:
        topo = self.detect("https://mt5:8765", "Windows", "Linux")
        assert topo["kind"] == topo["detected"] == "unknown" and topo["override"] is None
        assert any("MAQ_DEPLOYMENT_TOPOLOGY" in w for w in topo["warnings"])
        assert {n["role"]: n for n in topo["nodes"]}["gateway"]["location"] == "unknown"

    def test_missing_configuration_and_unclassified_cases(self) -> None:
        plain = self.detect("http://192.168.1.20:8765", None, "Darwin")
        assert plain["kind"] == "unknown" and plain["warnings"]
        assert (
            self.detect(None, None, "Linux", topology_override="single_host")["kind"]
            == "single_host"
        )

    def test_real_contradictions_still_warn(self) -> None:
        # loopback from the same OS is evidence of one machine: a "split" setting contradicts it
        assert self.detect(
            "http://127.0.0.1:8765", "Windows", "Windows", topology_override="split"
        )["warnings"]
        # a Tailscale address is another node: a "single_host" setting contradicts it
        tail = self.detect(
            "http://100.101.102.103:8765", "Windows", "Darwin", topology_override="single_host"
        )
        assert tail["detected"] == "split" and tail["warnings"]

    def test_runtime_endpoint(self, client: TestClient) -> None:
        runtime = client.get("/api/v1/runtime").json()
        assert runtime["topology"]["kind"] == "backend_only"
        assert (
            runtime["database"]["revision"]
            == runtime["database"]["head"]
            == "0027_account_type_ea_magic"
        )
        assert runtime["timezone"]["api"] == "UTC"
        assert runtime["gateway"]["configured"] is False
        assert "Mac" not in str(runtime)  # nothing hard-coded about the operator's machines


# =========================================================================== readiness
def ok_run(answers: dict[str, tuple[int, str]]) -> Callable[..., subprocess.CompletedProcess[str]]:
    seen: list[list[str]] = []

    def run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        # Never a prompt: only `--version` and the known local sign-in check.
        assert cmd[-1] == "--version" or cmd[-2:] == ["login", "status"], cmd
        code, out = answers.get(" ".join(cmd[-2:]), answers.get(cmd[-1], (0, "1.0.0")))
        return subprocess.CompletedProcess(cmd, code, stdout=out, stderr="")

    run.seen = seen  # type: ignore[attr-defined]
    return run


class TestReadiness:
    def prober(self, project: Path, run: Any, *, environ: dict[str, str] | None = None,
               reach: int | None = 404) -> AgentProber:  # fmt: skip
        def handler(request: httpx.Request) -> httpx.Response:
            assert "authorization" not in request.headers or request.url.path.endswith("/models")
            if reach is None:
                raise httpx.ConnectError("down", request=request)
            return httpx.Response(reach, json={"data": [{"id": "deepseek-ai/deepseek-v3.2"}]})

        return AgentProber(load_config(project / "config"), environ=environ or {}, run=run,
                           which=lambda c: f"/usr/bin/{c}", transport=httpx.MockTransport(handler),
                           home=project)  # fmt: skip

    def test_codex_sign_in_is_checked_locally(self, project: Path) -> None:
        yes = self.prober(
            project, ok_run({"login status": (0, "Logged in using ChatGPT")})
        ).probe_cli("gpt")
        assert yes.readiness and yes.readiness["authenticated"]["state"] == "yes"
        assert yes.readiness["installed"]["state"] == "yes"
        assert yes.readiness["model_accessible"]["state"] == "unverified"
        no = self.prober(project, ok_run({"login status": (1, "Not logged in")})).probe_cli("gpt")
        assert no.readiness and no.readiness["authenticated"]["state"] == "no"
        odd = self.prober(
            project, ok_run({"login status": (2, "error: unknown command")})
        ).probe_cli("gpt")
        assert odd.readiness and odd.readiness["authenticated"]["state"] == "unverified"

    def test_version_never_counts_as_sign_in(self, project: Path) -> None:
        run = ok_run({})
        claude = self.prober(
            project, run, environ={"ANTHROPIC_API_KEY": "sk-ant-secret-0000000000000000"}
        ).probe_cli("claude")
        assert claude.readiness and claude.readiness["installed"]["state"] == "yes"
        auth = claude.readiness["authenticated"]
        assert auth["state"] == "unverified" and "ANTHROPIC_API_KEY is set" in auth["detail"]
        assert "sk-ant-secret" not in str(claude)
        assert all(cmd[-1] == "--version" for cmd in run.seen)  # type: ignore[attr-defined]
        gemini = self.prober(project, ok_run({})).probe_cli("gemini")
        assert gemini.readiness and gemini.readiness["authenticated"]["state"] == "unverified"
        (project / ".gemini").mkdir()
        (project / ".gemini" / "oauth_creds.json").write_text("{}", encoding="utf-8")
        hinted = self.prober(project, ok_run({})).probe_cli("gemini")
        assert (
            hinted.readiness
            and "sign-in file is present" in hinted.readiness["authenticated"]["detail"]
        )

    def test_reachability_is_separate(self, project: Path) -> None:
        down = self.prober(project, ok_run({}), reach=None).probe_cli("claude")
        assert down.readiness and down.readiness["reachable"]["state"] == "no"
        assert down.readiness["installed"]["state"] == "yes"
        up = self.prober(project, ok_run({}), reach=401).probe_cli("claude")
        assert up.readiness and up.readiness["reachable"]["state"] == "yes"

    def test_nvidia_listing_does_not_prove_the_key(self, project: Path) -> None:
        env = {"NVIDIA_API_KEY": "nvapi-probe-key-000000000000"}
        ok = self.prober(project, ok_run({}), environ=env, reach=200).probe_nvidia()
        assert ok.readiness and ok.readiness["authenticated"]["state"] == "unverified"
        assert ok.readiness["model_accessible"]["state"] == "unverified"
        assert ok.readiness["reachable"]["state"] == "yes"
        rejected = self.prober(project, ok_run({}), environ=env, reach=401).probe_nvidia()
        assert rejected.readiness and rejected.readiness["authenticated"]["state"] == "no"

    def test_readiness_is_served_and_a_failed_check_blocks_selection(
        self, project: Path, make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = make_client(paid_analysis_enabled=True)
        before = {a["id"]: a for a in client.get("/api/v1/agents").json()}
        assert before["gpt"]["readiness"]["authenticated"]["state"] == "not_checked"
        results = self.prober(project, ok_run({"login status": (1, "Not logged in")})).probe_all()
        monkeypatch.setattr(AgentProber, "probe_all", lambda self: results)
        client.post("/api/v1/agents/probe")
        after = {a["id"]: a for a in client.get("/api/v1/agents").json()}
        gpt = after["gpt"]["readiness"]
        assert gpt["authenticated"]["state"] == "no" and gpt["installed"]["state"] == "yes"
        assert gpt["enabled"]["state"] == "yes" and gpt["running"]["state"] == "no"
        assert after["claude"]["readiness"]["authenticated"]["state"] == "unverified"
        assert after["gpt"]["readiness_checked_at"] is not None
        service = client.app.state.context.analysis  # type: ignore[attr-defined]
        monkeypatch.setattr("shutil.which", lambda c: f"/usr/bin/{c}")
        reasons = service.selectable_agents()
        assert reasons["gpt"] and "not signed in" in reasons["gpt"]
        assert reasons["claude"] is None  # unverified does not block, it is shown


# =========================================================================== migration 0003
def test_0003_marks_earlier_simulations_as_simulated(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    command.upgrade(alembic_config(url), "0002")
    db = Database(url)
    insert = (
        "INSERT INTO analysis_runs (id, source_key, source, data_origin, instrument, started_at,"
        " status, agents_ok, agents_failed, created_at, mode) VALUES "
        "(:id, :key, :source, :origin, 'EURUSD', '2026-11-14 09:00:00', 'completed', 3, 0,"
        " '2026-11-14 09:00:00', :mode)"
    )
    rows = [
        ("sim-demo", "operator:a", "operator", "demo", "offline_simulation"),  # Phase 2 bug case
        ("research", "operator:b", "operator", "demo", "research"),
        ("cycle", "cycle:c", "cycle_file", "demo", None),
        ("fixture", "fixture:d", "fixture", "fixture", None),
    ]
    with db.engine.begin() as connection:
        for id_, key, source, origin, mode in rows:
            connection.execute(text(insert), {"id": id_, "key": key, "source": source,
                                              "origin": origin, "mode": mode})  # fmt: skip
    db.upgrade()
    with db.engine.connect() as connection:
        flags = dict(connection.execute(text("SELECT id, simulated FROM analysis_runs")).all())
    assert {k: bool(v) for k, v in flags.items()} == {
        "sim-demo": True, "research": False, "cycle": False, "fixture": True,
    }  # fmt: skip
    assert (
        db.current_revision() == "0027_account_type_ea_magic"
    )  # head (0003 data migration verified above)
    with db.session() as session:
        session.add(Agent(id="x", display_name="x", role="research", provider="p", model="m",
                          transport="cli", readiness={"installed": {"state": "yes"}}))  # fmt: skip
    db.dispose()


# =========================================================================== M2: probes use the safe runner
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell double")
def test_probe_uses_the_safe_runner_without_a_prompt(project: Path, tmp_path: Path) -> None:
    """Production probes resolve explicitly and run through CliRunner (reduced env, no stdin)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    double = bin_dir / "codex"
    double.write_text(
        "#!/bin/sh\n"
        f'printf "%s|stdin=%s|token=%s\\n" "$*" "$(cat)" "${{MAQ_GATEWAY_TOKEN:-}}" >> "{log}"\n'
        'case "$1" in --version) echo "codex-cli 0.169.0";; '
        'login) echo "Logged in using ChatGPT";; *) exit 9;; esac\n',
        encoding="utf-8",
    )
    double.chmod(0o755)
    environ = {"PATH": f"{bin_dir}:/usr/bin:/bin", "MAQ_GATEWAY_TOKEN": "gw-secret-value"}
    prober = AgentProber(load_config(project / "config"), environ=environ,
                         transport=httpx.MockTransport(lambda r: httpx.Response(404)), home=project)  # fmt: skip
    result = prober.probe_cli("gpt")
    assert result.readiness and result.readiness["installed"]["state"] == "yes"
    assert result.readiness["authenticated"]["state"] == "yes"
    calls = log.read_text().splitlines()
    assert calls == ["--version|stdin=|token=", "login status|stdin=|token="]
    missing = AgentProber(load_config(project / "config"), environ={"PATH": str(tmp_path)},
                          transport=httpx.MockTransport(lambda r: httpx.Response(404)),
                          home=project).probe_cli("gpt")  # fmt: skip
    assert missing.available is False and "not found" in missing.detail

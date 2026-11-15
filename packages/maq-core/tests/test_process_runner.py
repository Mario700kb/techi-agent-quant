"""The safe CLI runner (ADR-0015 §11-13, T-CLI-01..09, T-WIN-03/05).

A Python script stands in for codex/claude: it is launched as ``[python, fake_cli.py, ...]``
(the same ``program + script`` layout as the Windows ``node.exe + codex.js`` mode). No real
provider CLI is started and no prompt ever reaches a provider.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from typing import ClassVar

import pytest

from maq_core.process import (
    PROVIDER_TEMPLATES,
    CliRunError,
    CliRunner,
    ResolutionError,
    ResolvedExecutable,
    Template,
    TemplateError,
    approved_template,
    child_environment,
    classify_failure,
    find_on_path,
    is_forbidden,
    resolve_executable,
    sha256_file,
)
from maq_core.process import runner as runner_module
from maq_core.process.resolve import _resolve_windows_shim, check_fallback_arguments

WINDOWS = sys.platform == "win32"
windows_only = pytest.mark.skipif(not WINDOWS, reason="Windows process-tree behaviour")
posix_only = pytest.mark.skipif(WINDOWS, reason="POSIX process-group behaviour")

FAKE_CLI = textwrap.dedent(
    """
    import json, os, subprocess, sys, time
    mode = sys.argv[1]
    args = sys.argv[2:]
    if mode == "echo":
        data = sys.stdin.read()
        print(json.dumps({"argv": args, "stdin": data}))
    elif mode == "env":
        print(json.dumps(dict(os.environ)))
    elif mode == "cwd":
        print(json.dumps({"cwd": os.getcwd(), "entries": os.listdir(".")}))
    elif mode == "write":
        open(args[0], "w", encoding="utf-8").write(sys.stdin.read()[:5])
    elif mode == "fail":
        sys.stderr.write(args[0]); sys.exit(1)
    elif mode == "grandchild":
        # A grandchild that inherits stdout (holds the pipe open), then the child waits.
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        open(args[0], "w").write(str(child.pid))
        time.sleep(120)
    elif mode == "orphan":
        # Exits at once but leaves a background grandchild (no pipes held).
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 stdin=subprocess.DEVNULL)
        open(args[0], "w").write(str(child.pid))
    elif mode == "sleep":
        time.sleep(120)
    """
)
PAYLOADS = ["a&b", "x|y", "^caret", "%PATH%", '"quoted"', "it's", "$(id)", "`id`", "; rm -rf /",
            "with space", "--flag-like"]  # fmt: skip


@pytest.fixture
def fake_cli(tmp_path: Path) -> ResolvedExecutable:
    script = tmp_path / "bin" / "fake_cli.py"
    script.parent.mkdir()
    script.write_text(FAKE_CLI, encoding="utf-8")
    python = os.path.realpath(sys.executable)
    return ResolvedExecutable(
        "fake", "node_script", python, sha256_file(python), str(script), sha256_file(script)
    )


def runner(executable: ResolvedExecutable, **kwargs: object) -> CliRunner:
    environ = kwargs.pop("environ", dict(os.environ))
    return CliRunner("test-account", executable, environ=environ, **kwargs)  # type: ignore[arg-type]


def pid_alive(pid: int) -> bool:
    if WINDOWS:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True,
                             text=True, check=False).stdout  # fmt: skip
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie still answers kill(0); treat it as gone once its state is Z.
    try:
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                               text=True, check=False).stdout.strip()  # fmt: skip
    except OSError:
        return True
    return bool(state) and not state.startswith("Z")


def wait_dead(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while pid_alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


class TestArgumentsAndStdin:
    def test_payloads_pass_literally_and_prompt_goes_through_stdin(
        self, fake_cli: ResolvedExecutable
    ) -> None:
        template = Template("t-echo", ("echo", *PAYLOADS))
        prompt = "SECRET-PROMPT & | %PATH% ^"
        result = runner(fake_cli).run(template, stdin_text=prompt, timeout=30)
        assert result.ok, result
        data = json.loads(result.stdout)
        assert data["argv"] == PAYLOADS  # no shell ever parsed them
        assert data["stdin"] == prompt

    def test_model_is_validated_and_allowlisted(self, fake_cli: ResolvedExecutable) -> None:
        template = Template("t-model", ("echo", "--model", "{model}"))
        ok = runner(fake_cli).run(template, timeout=30, model="gpt-5.1", allowed_models={"gpt-5.1"})
        assert json.loads(ok.stdout)["argv"] == ["--model", "gpt-5.1"]
        for bad in ("-rf", "gpt 5", "x&y", "a" * 65):
            with pytest.raises(CliRunError, match="invalid_model"):
                runner(fake_cli).run(template, timeout=30, model=bad, allowed_models={bad})
        with pytest.raises(CliRunError, match="not allowed"):
            runner(fake_cli).run(template, timeout=30, model="other", allowed_models={"gpt-5.1"})

    def test_output_file_is_runner_generated_and_removed(
        self, fake_cli: ResolvedExecutable, tmp_path: Path
    ) -> None:
        template = Template("t-write", ("write", "{output_file}"))
        seen: list[str] = []
        original = runner_module.tempfile.mkdtemp

        def spy(**kwargs: str) -> str:
            path = original(**kwargs)
            seen.append(path)
            return path

        runner_module.tempfile.mkdtemp = spy  # type: ignore[assignment]
        try:
            result = runner(fake_cli).run(template, stdin_text="hello world", timeout=30)
        finally:
            runner_module.tempfile.mkdtemp = original  # type: ignore[assignment]
        assert result.output == "hello"
        assert seen and not os.path.exists(seen[0])  # the per-call directory is gone

    def test_working_directory_is_empty_and_not_the_repository(
        self, fake_cli: ResolvedExecutable
    ) -> None:
        result = runner(fake_cli).run(Template("t-cwd", ("cwd",)), timeout=30)
        data = json.loads(result.stdout)
        assert data["entries"] == []
        assert Path(data["cwd"]).resolve() != Path.cwd().resolve()


class TestEnvironment:
    SECRETS: ClassVar[dict[str, str]] = {
        "MAQ_GATEWAY_TOKEN": "gw", "MAQ_API_DATABASE_URL": "postgresql://u:p@h/db",
        "NVIDIA_API_KEY": "nv", "OPENAI_API_KEY": "o", "ANTHROPIC_API_KEY": "a",
        "CLAUDE_CODE_OAUTH_TOKEN": "c", "GEMINI_API_KEY": "g", "NODE_OPTIONS": "--require x",
        "NODE_PATH": "/x", "BINANCE_API_SECRET": "b", "MAQ_API_SESSION_KEY_FILE": "/k",
        "LD_PRELOAD": "/evil.so", "PYTHONPATH": "/evil",
    }  # fmt: skip

    def test_child_sees_only_the_allowlist(self, fake_cli: ResolvedExecutable) -> None:
        environ = {**os.environ, **self.SECRETS}
        result = runner(fake_cli, environ=environ).run(Template("t-env", ("env",)), timeout=30)
        child = json.loads(result.stdout)
        leaked = set(self.SECRETS) & {k.upper() for k in child}
        assert leaked == set()
        assert child.get("TERM") == "dumb" and child.get("NO_COLOR") == "1"
        if WINDOWS:  # T-WIN-03: the Windows minimum is present
            upper = {k.upper() for k in child}
            assert {"SYSTEMROOT", "COMSPEC", "PATHEXT"} <= upper

    def test_network_variables_only_when_named(self) -> None:
        env = {"PATH": "/bin", "HTTPS_PROXY": "http://proxy:3128", "NODE_EXTRA_CA_CERTS": "/ca"}
        assert "HTTPS_PROXY" not in child_environment(env, windows=False)
        named = child_environment(env, network=["HTTPS_PROXY", "NODE_EXTRA_CA_CERTS", "MAQ_X"],
                                  windows=False)  # fmt: skip
        assert named["HTTPS_PROXY"] == "http://proxy:3128" and "MAQ_X" not in named
        assert named["NODE_EXTRA_CA_CERTS"] == "/ca"

    def test_windows_names_match_case_insensitively(self) -> None:
        env = {"Path": "C:\\Windows", "SYSTEMROOT": "C:\\Windows", "comspec": "cmd.exe",
               "NODE_OPTIONS": "--require x"}  # fmt: skip
        out = child_environment(env, windows=True)
        assert out["PATH"] == "C:\\Windows" and out["SystemRoot"] == "C:\\Windows"
        assert out["ComSpec"] == "cmd.exe" and "NODE_OPTIONS" not in out

    @pytest.mark.parametrize("name", sorted(SECRETS))
    def test_forbidden_names(self, name: str) -> None:
        assert is_forbidden(name)

    def test_allowed_names_are_not_forbidden(self) -> None:
        for name in ("PATH", "HOME", "SystemRoot", "NODE_EXTRA_CA_CERTS", "TEMP"):
            assert not is_forbidden(name)


class TestTimeoutAndCleanup:
    def test_timeout_kills_the_whole_tree_within_the_bound(
        self, fake_cli: ResolvedExecutable, tmp_path: Path
    ) -> None:
        pid_file = tmp_path / "grandchild.pid"
        cli = runner(fake_cli, kill_grace_seconds=1.0)
        start = time.monotonic()
        result = cli.run(Template("t-gc", ("grandchild", str(pid_file))), timeout=2)
        elapsed = time.monotonic() - start
        assert result.code == "timeout"
        # T-CLI-05/08: timeout + 5 s (Windows) / + 6 s (POSIX), even with a pipe-holding grandchild.
        assert elapsed < 2 + (5 if WINDOWS else 6), elapsed
        assert result.cleanup_ok
        assert wait_dead(int(pid_file.read_text()))
        assert not cli.blocked

    def test_orphaned_grandchild_is_killed_after_a_normal_exit(
        self, fake_cli: ResolvedExecutable, tmp_path: Path
    ) -> None:
        pid_file = tmp_path / "orphan.pid"
        result = runner(fake_cli).run(Template("t-orphan", ("orphan", str(pid_file))), timeout=30)
        assert result.exit_code == 0 and result.cleanup_ok
        assert wait_dead(int(pid_file.read_text()))

    def test_cancellation_uses_the_same_path(self, fake_cli: ResolvedExecutable) -> None:
        cancel = threading.Event()
        threading.Timer(0.5, cancel.set).start()
        start = time.monotonic()
        result = runner(fake_cli, kill_grace_seconds=1.0).run(
            Template("t-sleep", ("sleep",)), timeout=60, cancel=cancel
        )
        assert result.code == "cancelled" and result.cleanup_ok
        assert time.monotonic() - start < 10

    @posix_only
    def test_incomplete_cleanup_blocks_the_account(
        self, fake_cli: ResolvedExecutable, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        critical: list[str] = []
        cli = runner(fake_cli, on_critical=lambda code, message: critical.append(code))
        monkeypatch.setattr(runner_module, "_wait_group_gone", lambda pgid, seconds: False)
        monkeypatch.setattr(runner_module, "_group_gone", lambda pgid: False)
        result = cli.run(Template("t-echo", ("echo",)), timeout=30)
        assert not result.cleanup_ok and critical == ["cleanup_incomplete"]
        with pytest.raises(CliRunError, match="cleanup_incomplete"):
            cli.run(Template("t-echo", ("echo",)), timeout=30)
        monkeypatch.setattr(runner_module, "_group_gone", lambda pgid: True)
        assert not cli.blocked  # the leftovers are gone: the account is usable again

    def test_timeout_bounds(self, fake_cli: ResolvedExecutable) -> None:
        for bad in (0, -1, 901):
            with pytest.raises(CliRunError, match="invalid_timeout"):
                runner(fake_cli).run(Template("t-echo", ("echo",)), timeout=bad)

    def test_concurrency_limit(self, fake_cli: ResolvedExecutable) -> None:
        with pytest.raises(ValueError):
            runner(fake_cli, max_concurrency=5)


class TestPinningAndErrors:
    def test_changed_script_is_refused(self, fake_cli: ResolvedExecutable) -> None:
        assert fake_cli.script is not None
        Path(fake_cli.script).write_text(FAKE_CLI + "\n# tampered\n", encoding="utf-8")
        with pytest.raises(CliRunError, match="executable_changed"):
            runner(fake_cli).run(Template("t-echo", ("echo",)), timeout=30)

    def test_failure_is_classified(self, fake_cli: ResolvedExecutable) -> None:
        cases = {
            "Error: not logged in. Run codex login": "not_signed_in",
            "You've hit your usage limit": "usage_limit",
            "429 Too Many Requests": "rate_limited",
            "unknown model 'x'": "model_unavailable",
            "segfault": "cli_error",
        }
        for message, code in cases.items():
            result = runner(fake_cli).run(Template("t-fail", ("fail", message)), timeout=30)
            assert result.code == code and result.exit_code == 1
        assert classify_failure("Unauthorized (401)") == "not_signed_in"

    def test_stderr_tail_is_redacted_and_bounded(self, fake_cli: ResolvedExecutable) -> None:
        token = "sk-" + "A1b2C3d4" * 6
        message = "x" * 5000 + f" Authorization: Bearer {token}"
        result = runner(fake_cli).run(Template("t-fail", ("fail", message)), timeout=30)
        assert token not in result.stderr_tail
        assert len(result.stderr_tail) <= 2048 + 64

    def test_logs_never_contain_prompt_environment_or_stdout(
        self, fake_cli: ResolvedExecutable, caplog: pytest.LogCaptureFixture
    ) -> None:
        environ = {**os.environ, "MAQ_GATEWAY_TOKEN": "GATEWAY-TOKEN-VALUE"}
        with caplog.at_level(logging.DEBUG, logger="maq_core.process"):
            result = runner(fake_cli, environ=environ).run(
                Template("t-echo", ("echo",)), stdin_text="PROMPT-TEXT-123", timeout=30
            )
        assert "PROMPT-TEXT-123" in result.stdout  # the child did receive it
        text = caplog.text
        assert "PROMPT-TEXT-123" not in text
        assert "GATEWAY-TOKEN-VALUE" not in text
        assert "template=t-echo" in text and "executable=" in text


class TestTemplates:
    def test_shipped_config_uses_approved_templates(self) -> None:
        import yaml

        root = Path(__file__).resolve().parents[3]
        cli = yaml.safe_load((root / "config" / "model_config.yaml").read_text())["cli"]
        for provider in ("gpt", "claude", "gemini"):
            assert approved_template(provider, cli[provider]["args"]).args == tuple(
                cli[provider]["args"]
            )

    def test_unapproved_arguments_are_refused(self) -> None:
        with pytest.raises(TemplateError, match="not an approved template"):
            approved_template("claude", ["-p", "--dangerously-skip-permissions"])
        with pytest.raises(TemplateError):
            approved_template("unknown", [])

    def test_unknown_variables_are_rejected(self) -> None:
        with pytest.raises(TemplateError):
            Template("bad", ("{prompt}",))

    def test_no_template_puts_the_prompt_in_argv(self) -> None:
        for templates in PROVIDER_TEMPLATES.values():
            for template in templates:
                assert all("prompt" not in a.lower() for a in template.args)


class TestResolution:
    def test_relative_path_entries_are_never_searched(self, tmp_path: Path) -> None:
        exe = tmp_path / "tool"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
        if WINDOWS:
            pytest.skip("POSIX PATH semantics")
        cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            assert find_on_path("tool", {"PATH": ".:"}) is None
            assert find_on_path("tool", {"PATH": f"relative:{tmp_path}"}) == str(exe)
        finally:
            os.chdir(cwd)

    @posix_only
    def test_resolution_pins_an_absolute_path_and_hash(self, tmp_path: Path) -> None:
        exe = tmp_path / "tool"
        exe.write_text("#!/bin/sh\necho 1\n")
        exe.chmod(0o755)
        resolved = resolve_executable("tool", environ={"PATH": str(tmp_path)})
        assert resolved.mode == "native" and resolved.program == os.path.realpath(exe)
        assert resolved.program_sha256 == sha256_file(exe)

    @pytest.mark.parametrize("command", ["", "codex exec", "./codex", "bin/codex", "a\nb"])
    def test_invalid_commands(self, command: str) -> None:
        with pytest.raises(ResolutionError):
            resolve_executable(command, environ={"PATH": "/nonexistent"})

    def test_missing_cli(self) -> None:
        with pytest.raises(ResolutionError, match="not found"):
            resolve_executable("no-such-cli-xyz", environ={"PATH": "/nonexistent"})

    def _shim_tree(self, root: Path, *, node: bool, script: bool, vendor: bool) -> Path:
        shim = root / "codex.cmd"
        shim.parent.mkdir(parents=True, exist_ok=True)
        shim.write_text("@ECHO off\r\n")
        package = root / "node_modules" / "@openai" / "codex"
        if script:
            (package / "bin").mkdir(parents=True)
            (package / "bin" / "codex.js").write_text("// entry")
        if node:
            (root / "node.exe").write_bytes(b"MZnode")
        if vendor:
            target = package / "node_modules" / "@openai" / "codex-win32-x64" / "vendor"
            target = target / "x86_64-pc-windows-msvc" / "bin"
            target.mkdir(parents=True)
            (target / "codex.exe").write_bytes(b"MZcodex")
        return shim

    def test_npm_shim_mode_a_node_and_script(self, tmp_path: Path) -> None:
        shim = self._shim_tree(tmp_path / "npm", node=True, script=True, vendor=True)
        resolved = _resolve_windows_shim("codex", str(shim), {"PATH": ""})
        assert resolved.mode == "node_script" and not resolved.degraded
        assert resolved.program.endswith("node.exe") and resolved.script is not None
        assert resolved.script.endswith("codex.js")

    def test_npm_shim_mode_b_vendor_binary(self, tmp_path: Path) -> None:
        shim = self._shim_tree(tmp_path / "npm", node=False, script=True, vendor=True)
        resolved = _resolve_windows_shim("codex", str(shim), {"PATH": ""})
        assert resolved.mode == "vendor_binary" and resolved.program.endswith("codex.exe")

    def test_shim_fallback_is_degraded_and_refuses_spaces(self, tmp_path: Path) -> None:
        shim = self._shim_tree(tmp_path / "npm", node=False, script=False, vendor=False)
        resolved = _resolve_windows_shim("other", str(shim), {"PATH": ""})
        assert resolved.mode == "cmd_fallback" and resolved.degraded
        spaced = self._shim_tree(tmp_path / "with space", node=False, script=False, vendor=False)
        with pytest.raises(ResolutionError, match="allowlist"):
            _resolve_windows_shim("other", str(spaced), {"PATH": ""})

    @pytest.mark.parametrize("payload", ["a&b", "x|y", "^", "%PATH%", '"', "a b", "<x", "x>y"])
    def test_fallback_argument_allowlist(self, payload: str) -> None:
        with pytest.raises(ResolutionError):
            check_fallback_arguments(["exec", payload])
        check_fallback_arguments(["exec", "--skip-git-repo-check", "-", "C:/tmp/out.txt"])


@windows_only
class TestWindows:
    """Windows-only (CI windows-latest): Job Object containment and .cmd/.exe launching."""

    def test_exe_is_spawned_directly(self) -> None:
        resolved = resolve_executable(os.path.realpath(sys.executable))
        assert resolved.mode == "native"

    def test_ps1_is_refused(self, tmp_path: Path) -> None:
        script = tmp_path / "codex.ps1"
        script.write_text("Write-Output 1")
        with pytest.raises(ResolutionError):
            resolve_executable(str(script))

    def test_script_path_with_spaces_in_direct_mode(self, tmp_path: Path) -> None:
        folder = tmp_path / "dir with space"
        folder.mkdir()
        script = folder / "fake_cli.py"
        script.write_text(FAKE_CLI, encoding="utf-8")
        python = os.path.realpath(sys.executable)
        resolved = ResolvedExecutable("fake", "node_script", python, sha256_file(python),
                                      str(script), sha256_file(script))  # fmt: skip
        result = runner(resolved).run(Template("t-echo", ("echo", *PAYLOADS)), timeout=30)
        assert json.loads(result.stdout)["argv"] == PAYLOADS

    def _cmd_double(self, tmp_path: Path) -> ResolvedExecutable:
        folder = tmp_path / "shim"
        folder.mkdir()
        script = folder / "fake_cli.py"
        script.write_text(FAKE_CLI, encoding="utf-8")
        shim = folder / "fake.cmd"
        shim.write_text(f'@"{os.path.realpath(sys.executable)}" "{script}" %*\r\n')
        return _resolve_windows_shim("fake", str(shim), {"PATH": ""})

    def test_cmd_double_with_grandchild_times_out_cleanly(self, tmp_path: Path) -> None:
        resolved = self._cmd_double(tmp_path)
        if resolved.degraded is False:
            pytest.skip("not a fallback shim")
        pid_file = tmp_path / "gc.pid"
        start = time.monotonic()
        result = runner(resolved).run(Template("t-gc", ("grandchild", str(pid_file))), timeout=3)
        assert result.code == "timeout" and result.cleanup_ok
        assert time.monotonic() - start < 3 + 5
        assert wait_dead(int(pid_file.read_text()))

    def test_cmd_fallback_refuses_metacharacters_before_spawn(self, tmp_path: Path) -> None:
        resolved = self._cmd_double(tmp_path)
        with pytest.raises(CliRunError, match="refused"):
            runner(resolved).run(Template("t-echo", ("echo", "a&calc")), timeout=10)

    def test_job_reports_no_process_after_cancel(self, fake_cli: ResolvedExecutable) -> None:
        cancel = threading.Event()
        threading.Timer(0.5, cancel.set).start()
        result = runner(fake_cli).run(Template("t-sleep", ("sleep",)), timeout=60, cancel=cancel)
        assert result.code == "cancelled" and result.cleanup_ok


def test_runner_code_has_no_shell_paths() -> None:
    """No shell, no list2cmdline, no call-time PATH lookup in the runner (T-CLI-01, §11)."""
    import ast

    for module in ("runner", "resolve", "winjob"):
        path = Path(runner_module.__file__).with_name(f"{module}.py")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if keyword.arg == "shell":
                        assert isinstance(keyword.value, ast.Constant)
                        assert keyword.value.value is False, f"{module}: shell=True"
            if isinstance(node, ast.Attribute):
                assert node.attr not in ("list2cmdline", "which"), f"{module}: {node.attr}"
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert node.value.lower() not in ("cmd", "cmd.exe", "/c"), module


class _FakeJob:
    """Stands in for winjob.Job to exercise the Windows bookkeeping on any OS."""

    def __init__(self, ids: list[list[int]] | None = None, fail_query: bool = False) -> None:
        self.ids = ids or [[]]
        self.fail_query = fail_query
        self.closed = False
        self.terminated = 0

    def process_ids(self) -> list[int]:
        if self.fail_query:
            raise OSError(5, "access denied")
        return self.ids.pop(0) if len(self.ids) > 1 else self.ids[0]

    def terminate(self, pid: int | None = None) -> None:
        self.terminated += 1

    def wait_empty(self, seconds: float) -> bool:
        return not self.process_ids()

    def close(self) -> None:
        self.closed = True


class TestJobBookkeeping:
    def finished(self, fake_cli: ResolvedExecutable, job: _FakeJob) -> tuple[CliRunner, bool]:
        cli = runner(fake_cli)
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        return cli, cli._finish(process, None, job)  # type: ignore[arg-type]

    def test_clean_job_is_closed(self, fake_cli: ResolvedExecutable) -> None:
        job = _FakeJob()
        cli, ok = self.finished(fake_cli, job)
        assert ok and job.closed and not cli.blocked

    def test_survivors_are_terminated_then_verified(self, fake_cli: ResolvedExecutable) -> None:
        job = _FakeJob(ids=[[42], []])
        _, ok = self.finished(fake_cli, job)
        assert ok and job.terminated == 1

    def test_unqueryable_job_fails_closed(self, fake_cli: ResolvedExecutable) -> None:
        job = _FakeJob(fail_query=True)
        cli, ok = self.finished(fake_cli, job)
        assert not ok and not job.closed and cli.blocked

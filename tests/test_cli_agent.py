"""CLICompletionAgent runs a real subprocess (`python -c ...`) standing in for codex/claude/gemini.

Since Phase 3.2a / M2 it goes through ``maq_core.process.CliRunner`` (no shell, pinned
executable, approved template, stdin prompt, verified tree kill). The tests pass an explicit
test template and the pinned Python interpreter; production agents only accept the approved
provider templates from ``maq_core.process.templates``.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

from agents.base_agent import AgentConfig
from agents.cli_agent import CLICompletionAgent
from agents.prompt_loader import load_output_schema
from maq_core.process import CliRunError, ResolvedExecutable, Template, sha256_file
from tests.factories import research_signal

# Echo the prompt's length into the file given as argv[1], or exit with a code.
WRITE_OUTPUT_FILE = "import sys; open(sys.argv[1], 'w').write(sys.stdin.read()[:5])"
FAIL = "import sys; sys.stderr.write('boom'); sys.exit(3)"
SLEEP = "import time; time.sleep(60)"


@pytest.fixture
def temp_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Route tempfile into an isolated directory so leaked files are visible."""
    directory = tmp_path / "tmp"
    directory.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    return directory


def python_executable() -> ResolvedExecutable:
    python = os.path.realpath(sys.executable)
    return ResolvedExecutable("python", "native", python, sha256_file(python))


def make_agent(args: list[str], **kwargs) -> CLICompletionAgent:
    return CLICompletionAgent(
        config=AgentConfig(name="claude", model="cli"),
        schema=load_output_schema(),
        system_prompt="system",
        command="python",
        args=args,
        timeout_seconds=kwargs.pop("timeout_seconds", 30),
        template=Template("test-python", tuple(args)),
        executable=python_executable(),
        **kwargs,
    )


def test_reads_output_file_and_removes_it(temp_dir: Path) -> None:
    agent = make_agent(["-c", WRITE_OUTPUT_FILE, "{output_file}"])
    assert agent._run_cli("hello world") == "hello"
    assert list(temp_dir.iterdir()) == []


def test_failed_command_raises_and_cleans_up(temp_dir: Path) -> None:
    # Regression: the temp output file used to leak whenever the CLI failed.
    agent = make_agent(["-c", FAIL, "{output_file}"])
    with pytest.raises(RuntimeError, match=r"CLI command failed \(3\): boom"):
        agent._run_cli("prompt")
    assert list(temp_dir.iterdir()) == []


def test_timeout_cleans_up(temp_dir: Path) -> None:
    agent = make_agent(["-c", SLEEP, "{output_file}"], timeout_seconds=5)
    with pytest.raises(CliRunError) as raised:
        agent._run_cli("prompt")
    assert raised.value.code == "timeout"
    assert raised.value.result is not None and raised.value.result.cleanup_ok
    assert list(temp_dir.iterdir()) == []


def test_timeout_is_clamped_to_the_documented_range() -> None:
    assert make_agent(["-c", "pass"], timeout_seconds=1).timeout_seconds == 5
    assert make_agent(["-c", "pass"], timeout_seconds=10_000).timeout_seconds == 900


def test_response_json_field_is_extracted() -> None:
    payload = json.dumps({"response": "  inner text  ", "stats": {}})
    agent = make_agent(["-c", f"print({payload!r})"], response_json_field="response")
    assert agent._run_cli("prompt") == "inner text"


def test_non_json_output_is_invalid_output() -> None:
    agent = make_agent(["-c", "print('not json')"], response_json_field="response")
    with pytest.raises(CliRunError, match="invalid_output"):
        agent._run_cli("prompt")


def test_generate_signal_validates_and_tags_model() -> None:
    signal = research_signal(model="gpt")  # the agent overrides `model` with its own name
    script = f"import sys; sys.stdin.read(); print({json.dumps(signal)!r})"
    agent = make_agent(["-c", script])
    result = agent.generate_signal({"symbol": "EURUSD", "timeframe": "M15", "bars": []})
    assert result["model"] == "claude"
    assert result["action"] == "BUY"
    assert "system" in agent.last_prompt


def test_generate_signal_rejects_schema_violations() -> None:
    bad = research_signal(confidence=1.7)
    agent = make_agent(["-c", f"print({json.dumps(bad)!r})"])
    with pytest.raises(ValueError):
        agent.generate_signal({"symbol": "EURUSD"})


def test_unapproved_arguments_are_refused_before_any_process() -> None:
    agent = CLICompletionAgent(
        config=AgentConfig(name="claude", model="cli"), schema=load_output_schema(),
        system_prompt="system", command="python", args=["-c", "print(1)"],
    )  # fmt: skip
    assert agent.runner is None
    with pytest.raises(CliRunError, match="template_not_approved"):
        agent._run_cli("prompt")


def test_missing_cli_is_reported_on_use() -> None:
    agent = CLICompletionAgent(
        config=AgentConfig(name="claude", model="cli"), schema=load_output_schema(),
        system_prompt="system", command="no-such-cli-xyz", args=["-p", "--output-format", "text"],
    )  # fmt: skip
    with pytest.raises(CliRunError, match="not_installed"):
        agent._run_cli("prompt")

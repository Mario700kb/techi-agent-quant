"""The Windows preparation scripts: read-only diagnostics and the version fingerprint."""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.fakes import mt5 as c
from tests.fakes.mt5 import FakeMT5

REPO_ROOT = Path(__file__).resolve().parents[1]
WRITE_CALLS = {
    "order_send",
    "order_check",
    "order_calc_margin",
    "order_calc_profit",
    "positions_close",
}


def load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up while the class is built
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("script", ["mt5_diagnostics.py", "mt5_smoke.py", "version_alignment.py"])
def test_diagnostic_scripts_never_call_a_trading_function(script: str) -> None:
    tree = ast.parse((REPO_ROOT / "scripts" / script).read_text())
    called = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not called & WRITE_CALLS


class TestDiagnostics:
    @pytest.fixture
    def terminal(self, fake_mt5: FakeMT5, tmp_path: Path) -> tuple[FakeMT5, Path]:
        fake_mt5.add_symbol("XAUUSD.a", bid=2650.1, ask=2650.4, digits=2, point=0.01)
        fake_mt5.add_symbol("EURUSD", bid=1.085, ask=1.0851)
        fake_mt5.account = {**(fake_mt5.account or {}), "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO,
                            "login": 12345678, "server": "Broker-Demo"}  # fmt: skip
        fake_mt5.terminal_info = lambda: c._Record(connected=True, trade_allowed=False, build=4000)  # type: ignore[attr-defined]
        exe = tmp_path / "terminal64.exe"
        exe.write_bytes(b"")
        return fake_mt5, exe

    def test_demo_account_passes_and_masks_the_login(
        self, terminal: tuple[FakeMT5, Path], tmp_path: Path, capsys: Any
    ) -> None:
        fake, exe = terminal
        diagnostics = load("mt5_diagnostics")
        out = tmp_path / "diag.json"
        code = diagnostics.run(["--terminal", str(exe), "--json", str(out)], mt5=fake)
        text = capsys.readouterr().out
        report = json.loads(out.read_text())
        names = {check["name"]: check for check in report["checks"]}
        assert names["execution lock"]["ok"] is True
        assert names["account type"]["detail"] == "DEMO"
        assert names["tick XAUUSD.a"]["ok"] is True  # broker suffix resolved
        assert "12345678" not in text and "*****678" in text
        assert fake.sent_requests == []
        assert not fake.initialized  # shut down again
        # Fake ticks are old, and the fake has no bars: reported as failures, exit 1.
        assert code in (0, 1)

    @pytest.mark.parametrize("mode", [c.ACCOUNT_TRADE_MODE_REAL, c.ACCOUNT_TRADE_MODE_CONTEST, 9])
    def test_a_non_demo_account_is_blocking(
        self, terminal: tuple[FakeMT5, Path], mode: int
    ) -> None:
        fake, exe = terminal
        fake.account = {**(fake.account or {}), "trade_mode": mode}
        assert load("mt5_diagnostics").run(["--terminal", str(exe)], mt5=fake) == 2

    def test_missing_terminal_fails_cleanly(self, fake_mt5: FakeMT5, capsys: Any) -> None:
        code = load("mt5_diagnostics").run(
            ["--terminal", "C:/nowhere/terminal64.exe"], mt5=fake_mt5
        )
        assert code == 1
        assert "not found" in capsys.readouterr().out
        assert not fake_mt5.initialized

    def test_unreadable_positions_are_not_zero(
        self, terminal: tuple[FakeMT5, Path], monkeypatch: pytest.MonkeyPatch, capsys: Any
    ) -> None:
        fake, exe = terminal
        monkeypatch.setattr(fake, "positions_get", lambda **_: None)
        load("mt5_diagnostics").run(["--terminal", str(exe)], mt5=fake)
        assert "unknown, not empty" in capsys.readouterr().out


class TestVersionAlignment:
    def test_fingerprint_has_no_secret_values(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-very-secret-value")
        alignment = load("version_alignment")
        out = tmp_path / "fp.json"
        assert alignment.main(["--out", str(out)]) == 0
        text = out.read_text()
        assert "very-secret" not in text
        data = json.loads(text)
        assert data["env"]["NVIDIA_API_KEY"] == "set"
        assert data["execution"]["broker_writes_locked"] is True
        assert data["packages"]["maq-api"] is not None

    def test_compare_flags_code_differences_but_not_machine_ones(self, capsys: Any) -> None:
        alignment = load("version_alignment")
        mine = alignment.fingerprint()
        mine["git"]["uncommitted_files"] = 0
        other = json.loads(json.dumps(mine))
        other["platform"] = "Windows 11 AMD64"
        other["packages"]["MetaTrader5"] = "5.0.5509"
        assert alignment.compare(mine, other) == 0
        other["git"]["commit"] = "0" * 40
        other["locks"]["uv.lock"] = "deadbeef"
        assert alignment.compare(mine, other) == 1
        out = capsys.readouterr().out
        assert "! git.commit" in out and "~ platform" in out


@pytest.fixture(scope="module")
def script() -> str:
    return (REPO_ROOT / "scripts" / "windows" / "Start-TechiGateway.ps1").read_text(
        encoding="utf-8"
    )


class TestGatewayOperatorScript:
    """scripts/windows/Start-TechiGateway.ps1 -- PowerShell is not available here, so check it statically."""

    def test_never_touches_the_firewall_or_port_forwarding(self, script: str) -> None:
        lowered = script.lower()
        for forbidden in ("new-netfirewallrule", "set-netfirewall", "netsh", "portproxy", "add-netnat",
                          "upnp", "set-executionpolicy"):  # fmt: skip
            assert forbidden not in lowered, forbidden

    def test_never_sends_orders(self, script: str) -> None:
        assert not any(
            word in script for word in ("order_send", "order_check", "--live", "/orders")
        )

    def test_defaults_to_loopback_and_runs_diagnostics_before_starting(self, script: str) -> None:
        assert '[string]$BindAddress = "127.0.0.1"' in script
        diagnostics = script.index("scripts/mt5_diagnostics.py")
        start = script.index('"maq-gateway"')
        assert diagnostics < start
        assert "if ($diag -eq 2)" in script and "exit 2" in script  # non-demo / no lock: stop

    def test_never_prints_the_token(self, script: str) -> None:
        assert "value not shown" in script
        assert "Write-Host $token" not in script and '$env:MAQ_GATEWAY_TOKEN"' not in script

    def test_bind_policy_matches_the_gateway(self, script: str) -> None:
        for snippet in ("$b[0] -eq 10", "$b[1] -ge 16 -and $b[1] -le 31", "$b[0] -eq 192 -and $b[1] -eq 168",
                        "$b[1] -ge 64 -and $b[1] -le 127"):  # fmt: skip
            assert snippet in script

    def test_server_offset_defaults_to_auto_and_is_validated(self, script: str) -> None:
        assert '[string]$ServerOffsetHours = "auto"' in script
        assert "must be a number of hours" in script
        assert '"--server-offset-hours", "$ServerOffsetHours"' in script


@pytest.fixture(scope="module")
def dashboard_script() -> str:
    return (REPO_ROOT / "scripts" / "windows" / "Start-TechiDashboard.ps1").read_text(
        encoding="utf-8"
    )


class TestDashboardOperatorScript:
    """scripts/windows/Start-TechiDashboard.ps1: the single-host (all on Windows) layout."""

    def test_binds_loopback_only(self, dashboard_script: str) -> None:
        assert '"--host", "127.0.0.1"' in dashboard_script
        assert "--host 127.0.0.1" in dashboard_script
        assert "0.0.0.0" not in dashboard_script

    def test_never_enables_paid_analysis_or_trading(self, dashboard_script: str) -> None:
        assert "$env:MAQ_API_ENABLE_PAID_ANALYSIS =" not in dashboard_script
        assert "MAQ_API_ENABLE_PAID_ANALYSIS=1" not in dashboard_script.replace(" ", "")
        for word in ("order_send", "--live", "/orders", "netsh", "new-netfirewallrule"):
            assert word not in dashboard_script.lower()

    def test_never_prints_the_token_and_defaults_to_the_local_gateway(
        self, dashboard_script: str
    ) -> None:
        assert "value not shown" in dashboard_script
        assert "Write-Host $env:MAQ_GATEWAY_TOKEN" not in dashboard_script
        assert '"http://127.0.0.1:$GatewayPort"' in dashboard_script


class TestPhase32aHostChecks:
    """scripts/phase32a_w_checks.py (W-3..W-6 on the Windows host; review R3).

    Run here on POSIX; the Windows-only `.cmd` case runs on the operator's host (W-5)."""

    @pytest.fixture
    def checks(self) -> Any:
        return load("phase32a_w_checks")

    def test_never_sends_a_prompt_or_uses_a_provider_template(self) -> None:
        text = (REPO_ROOT / "scripts" / "phase32a_w_checks.py").read_text(encoding="utf-8")
        tree = ast.parse(text)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert not names & {"PROVIDER_TEMPLATES", "approved_template", "stdin_text"}
        assert "MAQ_API_ENABLE_PAID_ANALYSIS" not in text
        assert "TECHI_W5_MARKER" not in text  # its own text never matches the process scan

    def test_profile_paths_are_redacted(self, checks: Any) -> None:
        env = {"USERPROFILE": r"C:\Users\Some One"}
        assert checks.redact(r"c:\users\some one\bin\x.exe", env) == r"%USERPROFILE%\bin\x.exe"

    def test_w6_passes_and_names_only(self, checks: Any, capsys: Any) -> None:
        assert checks.w6() == 0
        out = capsys.readouterr().out
        assert "W-6: PASS" in out and "w6-synthetic-canary" not in out  # never a value

    def test_w6_fails_when_the_runner_leaks_the_environment(self, checks: Any,
                                                             monkeypatch: Any) -> None:  # fmt: skip
        from maq_core.process import runner

        monkeypatch.setattr(runner, "child_environment", lambda environ, **_: dict(environ))
        assert checks.w6() == 1

    @pytest.mark.skipif(sys.platform == "win32", reason="run on the host as W-5 (Job Object)")
    def test_w5_passes_with_a_grandchild(self, checks: Any, capsys: Any) -> None:
        code = checks.w5()
        assert code == 0, capsys.readouterr().out  # the script's own report explains a failure
        assert checks.leftovers() == []

    def test_w5_fails_on_leftover_processes(self, checks: Any, monkeypatch: Any,
                                            capsys: Any) -> None:  # fmt: skip
        """A survivor after any case fails W-5. w5() scans once before the run and once after
        each case: 1 case on POSIX, 2 on Windows (native + .cmd), so 2 or 3 scans (CI run
        43720372896: a 2-item fake ran out on windows-latest)."""
        scans: list[int] = []

        def fake_leftovers() -> list[str]:
            scans.append(len(scans))
            return [] if len(scans) == 1 else ["4242 python"]  # clean before, survivor after

        monkeypatch.setattr(checks, "leftovers", fake_leftovers)
        monkeypatch.setattr(checks, "TIMEOUT", 1.0)
        assert checks.w5() == 1, capsys.readouterr().out
        cases = 2 if checks.WINDOWS else 1
        assert len(scans) == 1 + cases
        report = capsys.readouterr().out
        assert "W-5: FAIL" in report and report.count('"4242 python"') == cases

    def test_unknown_check_is_refused(self, checks: Any) -> None:
        assert checks.main(["w9"]) == 2 and checks.main([]) == 2

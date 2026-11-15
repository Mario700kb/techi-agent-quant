"""The Mac reality: no MetaTrader5 package at all.

The test suite installs a fake MetaTrader5 (root conftest), which once hid that
the analysis stack could not even be imported on macOS. These tests run in a
fresh interpreter with the package *blocked*, so they see what an operator's
Mac sees: legacy modules import, an offline analysis completes through the API,
and any actual MT5 call fails closed.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

PRELUDE = """
import sys
sys.modules["MetaTrader5"] = None  # any `import MetaTrader5` now raises ImportError
sys.path.insert(0, {root!r})
"""


def run(code: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    script = tmp_path / "check.py"
    script.write_text(PRELUDE.format(root=str(REPO_ROOT)) + textwrap.dedent(code))
    return subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=120,
                          cwd=tmp_path)  # fmt: skip


def test_legacy_modules_import_and_mt5_calls_fail_closed(tmp_path: Path) -> None:
    result = run(
        """
        import fusion.fusion_engine, risk.risk_guard, risk.exposure_guard, risk.daily_guard
        import agents.cli_agent, agents.deepseek_agent, agents.agent_loader
        import execution.mt5_executor, orchestrator.cycle, tools.tool_registry
        from tools import mt5_tools
        from data.portfolio_state import PortfolioUnavailableError, get_open_positions
        try:
            mt5_tools.get_account_info()
        except RuntimeError as error:
            assert "not installed" in str(error), error
        else:
            raise SystemExit("an MT5 call succeeded without the package")
        try:
            get_open_positions()
        except PortfolioUnavailableError:
            pass
        else:
            raise SystemExit("unknown positions were reported as a list")
        assert mt5_tools.resolve_timeframe("H1") == 16385
        print("OK")
        """,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().endswith("OK")


def test_offline_analysis_completes_on_a_machine_without_mt5(tmp_path: Path) -> None:
    result = run(
        f"""
        import shutil, time
        from dataclasses import replace
        from pathlib import Path
        from fastapi.testclient import TestClient
        from maq_api.app import create_app
        from maq_api.settings import ApiSettings

        root = Path("project")
        shutil.copytree({str(REPO_ROOT / "config")!r}, root / "config")
        (root / "logs" / "cycles").mkdir(parents=True)
        from tests.auth_support import client_settings, signed_in_client
        settings = client_settings(ApiSettings.from_env({{"MAQ_HOME": str(root.resolve())}}),
                                   Path("secrets").resolve())
        with signed_in_client(create_app(settings)) as client:
            body = {{"instrument": "XAUUSD", "timeframe": "M15", "mode": "offline_simulation",
                     "agents": ["gpt", "claude", "gemini", "deepseek"]}}
            rid = client.post("/api/v1/analysis/requests", json=body).json()["id"]
            for _ in range(250):
                state = client.get(f"/api/v1/analysis/requests/{{rid}}").json()
                if state["state"] not in ("queued", "running"):
                    break
                time.sleep(0.02)
            assert state["state"] == "completed", state
            run = client.get(f"/api/v1/analysis-runs/{{state['run_id']}}").json()
            assert run["fusion"] is not None and len(run["outputs"]) == 4
        print("OK")
        """,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    assert result.stdout.strip().endswith("OK")

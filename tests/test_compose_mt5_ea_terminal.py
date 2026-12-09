"""The prepared ea-scalping terminal overlay (compose.onprem.mt5-ea-terminal.yaml): isolation, limits, trading off."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from tools.ci.check_ci_policy import check_compose, load_compose

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "compose.onprem.mt5-ea-terminal.yaml"
PRIMARY = ROOT / "compose.onprem.mt5.yaml"
TERMINAL_FILE = ROOT / "deploy" / "config" / "terminal-gateways.ea-scalping.json"


@pytest.fixture(scope="module")
def overlay() -> dict[str, Any]:
    return load_compose(OVERLAY)


def test_policy_accepts_it_and_it_is_not_in_the_stack() -> None:
    assert check_compose(OVERLAY) == []
    example = (ROOT / "deploy" / "config" / "compose-stack.env.example").read_text()
    assert "mt5-ea-terminal" not in example  # prepared, never part of the running stack
    deploy = (ROOT / "deploy" / "techi_ops" / "deploy.py").read_text()
    assert "mt5-ea-terminal" not in deploy  # not a reviewed techi-deploy overlay


def test_the_terminal_is_isolated_from_primary(overlay: dict[str, Any]) -> None:
    ea, primary = overlay["services"]["mt5-ea"], load_compose(PRIMARY)["services"]["mt5"]
    assert ea["user"] == "10004:10004" and primary["user"] == "10003:10003"
    assert set(ea["networks"]) == {"mt5ealink", "mt5eaegress"} and not set(ea["networks"]) & set(
        primary["networks"]
    )
    assert overlay["networks"]["mt5ealink"]["internal"] is True
    assert ea["volumes"] == ["${TECHI_MT5_EA_DIR:?set TECHI_MT5_EA_DIR (the lv_mt5_ea mount point, 10004:10004 0700)}"
                             ":/var/lib/techi-mt5"]  # fmt: skip
    assert "TECHI_MT5_DIR" not in json.dumps(overlay)  # never the primary prefix
    assert not set(ea["secrets"]) & set(primary["secrets"])
    assert all(
        "mt5ea" in name or name == "techi_terminal_lifecycle_pub" for name in overlay["secrets"]
    )
    assert "ports" not in ea and ea["image"].startswith("${TECHI_MT5EA_IMAGE:?")


def test_limits_hardening_and_health(overlay: dict[str, Any]) -> None:
    ea = overlay["services"]["mt5-ea"]
    assert (ea["cpus"], ea["mem_limit"], ea["memswap_limit"], ea["pids_limit"]) == (
        1.5,
        "${TECHI_MT5EA_MEM_LIMIT:-2048m}",  # P1-09 budget; the variable is the rollback lever
        "${TECHI_MT5EA_MEM_LIMIT:-2048m}",
        384,
    )
    assert (
        ea["read_only"] is True
        and ea["cap_drop"] == ["ALL"]
        and ea["security_opt"] == ["no-new-privileges:true"]
    )
    primary = load_compose(PRIMARY)["services"]["mt5"]["oom_score_adj"]
    assert primary < ea["oom_score_adj"] < 0  # protected (P1-09), but ended before primary
    assert (
        "healthcheck" not in ea
    )  # the image's own independent check (TCP + NON-DEMO sentinel) applies


def test_trading_is_disabled_by_default(overlay: dict[str, Any]) -> None:
    env = overlay["services"]["mt5-ea"]["environment"]
    assert env["MAQ_GATEWAY_ADMIN_TOKEN_FILE"].endswith(
        "techi_gateway_admin_token_mt5ea"
    )  # login only, own token
    assert (
        env["TECHI_MT5_LOGIN"] == "" and "MAQ_MT5_PASSWORD_FILE" not in env
    )  # dashboard-managed, no host password
    assert "MAQ_EA_HMAC_KEY_FILE" not in env  # EA bridge writes stay refused
    assert not any(
        "KILL" in key.upper() for key in env
    )  # no kill-switch file: the gateway refuses submit/modify
    api = overlay["services"]["api"]["environment"]
    assert (
        "MAQ_TERMINAL_LEDGER_RECORDING" not in api
        and api["MAQ_TERMINAL_LIFECYCLE_TERMINALS"] == "ea-scalping"
    )
    assert "docker.sock" not in OVERLAY.read_text()  # the api never gets the Docker socket
    text = OVERLAY.read_text()
    assert "INVESTOR" in text and not re.search(
        r"TECHI_MT5EA_LOGIN[:=] *\d", text
    )  # no account number in Git


def test_the_api_terminal_file_is_valid_and_only_tightens(tmp_path: Path) -> None:
    from dataclasses import replace

    from maq_api import terminal_gateways as tg
    from maq_api.settings import ApiSettings

    data = json.loads(TERMINAL_FILE.read_text())
    entry = data["terminals"][0]
    assert entry["terminal_id"] == "ea-scalping" and entry["restrictions"] == ["halt_new"]
    token = tmp_path / "token"
    token.write_text("ea-token-0123456789abcdef")
    token.chmod(0o600)
    entry["token_file"] = str(token)
    admin = tmp_path / "admin"
    admin.write_text("ea-admin-0123456789abcdef")
    admin.chmod(0o600)
    entry["admin_token_file"] = str(admin)
    file = tmp_path / "gw.json"
    file.write_text(json.dumps(data))
    configs = tg.load(
        replace(ApiSettings.from_env({"MAQ_HOME": str(tmp_path)}), terminal_gateways_file=str(file))
    )
    perms = tg.permissions(configs["ea-scalping"])
    assert not any(perms["effective"].values())

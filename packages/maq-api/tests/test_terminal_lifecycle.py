"""v03.7.1: account-number redaction, login retry control and the narrowly scoped terminal lifecycle (SYNTHETIC)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.redaction import mask_account_numbers
from maq_api.services.ai_accounts import ConfigError
from maq_api.services.terminal_accounts import TerminalAccounts
from maq_api.services.terminal_lifecycle import TerminalLifecycle

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 2, 3, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------- redaction (reported disclosure)
@pytest.mark.parametrize("line", [
    "PK\t0\t00:08:39.049\tNetwork\t'53162361': authorized on ICMarketsSC-Demo through Access Server UK - Demo",
    "MT5 login failed: '87654321': authorization on ICMarketsSC-Demo failed (Invalid account)",
    "account 1234567 refused",
])  # fmt: skip
def test_terminal_journal_lines_never_carry_a_full_account_number(line: str) -> None:
    masked = mask_account_numbers(line)
    assert not any(n in masked for n in ("53162361", "87654321", "1234567"))
    assert "*****361" in masked or "*****321" in masked or "****567" in masked


def test_prices_times_and_builds_are_kept() -> None:
    text = "tick 2650.45 at 00:08:39.049, build 6331, ping 125.01 ms"
    assert mask_account_numbers(text) == text


# ---------------------------------------------------------------------------- retry control
def test_failed_logins_wait_and_repeated_failures_wait_an_hour() -> None:
    clock = {"now": NOW}
    accounts = TerminalAccounts({}, clock=lambda: clock["now"])
    assert accounts.cooldown_until("ea-scalping") is None
    accounts.failures["ea-scalping"] = __import__("collections").deque([NOW], maxlen=20)
    assert accounts.cooldown_until("ea-scalping") == NOW + timedelta(seconds=60)
    clock["now"] = NOW + timedelta(seconds=61)
    assert accounts.cooldown_until("ea-scalping") is None
    accounts.failures["ea-scalping"].extend(NOW + timedelta(minutes=i) for i in range(1, 5))
    clock["now"] = NOW + timedelta(minutes=10)
    assert accounts.cooldown_until("ea-scalping") == NOW + timedelta(
        hours=1
    )  # 5 failures inside the hour


# ---------------------------------------------------------------------------- api side of the lifecycle
def test_the_api_writes_one_request_and_never_for_primary(tmp_path: Path) -> None:
    life = TerminalLifecycle(str(tmp_path / "lc"), ("ea-scalping", "primary"), clock=lambda: NOW)
    assert life.available("ea-scalping") and not life.available("primary")
    with pytest.raises(ConfigError, match="primary"):
        life.request("primary", "op")
    out = life.request("ea-scalping", "op")
    body = json.loads((tmp_path / "lc" / "ea-scalping.request").read_text())
    assert (
        set(body) == {"terminal_id", "action", "nonce", "requested_at", "requested_by"}
        and body["action"] == "restart"
    )
    assert out["nonce"] == body["nonce"]
    with pytest.raises(ConfigError, match="already waiting"):
        life.request("ea-scalping", "op")
    (tmp_path / "lc" / "ea-scalping.request").unlink()
    (tmp_path / "lc" / "ea-scalping.result").write_text(json.dumps({"nonce": out["nonce"], "status": "done",
                                                                    "at": NOW.isoformat(), "x": "dropped"}))  # fmt: skip
    status = life.status("ea-scalping")
    assert status["last_result"] == {"nonce": out["nonce"], "status": "done", "at": NOW.isoformat()}
    with pytest.raises(ConfigError, match="one restart per"):
        life.request("ea-scalping", "op")
    assert TerminalLifecycle(None, ("ea-scalping",)).status("ea-scalping")["available"] is False


# ---------------------------------------------------------------------------- host side of the lifecycle
def host_module() -> Any:
    path = ROOT / "deploy" / "host" / "techi-terminal-lifecycle"
    loader = importlib.machinery.SourceFileLoader("techi_terminal_lifecycle", str(path))
    spec = importlib.util.spec_from_loader("techi_terminal_lifecycle", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, dict[str, Any], list[list[str]]]:
    module = host_module()
    stack = tmp_path / "compose-stack.env"
    stack.write_text('TECHI_COMPOSE_OVERLAYS="compose.onprem.yaml compose.onprem.mt5-ea-terminal.yaml"\n'
                     'TECHI_EXTRA_ENV_FILES="/etc/techi/external-npm.env"\n')  # fmt: skip
    monkeypatch.setattr(module, "STACK_ENV", stack)
    calls: list[list[str]] = []

    def runner(command: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(command))
        return subprocess.CompletedProcess(command, 0, "", "")

    requests = tmp_path / "requests"
    requests.mkdir()
    config = {"request_dir": requests, "api_uid": os.getuid(), "terminals": {"ea-scalping": "mt5-ea"},
              "min_interval": timedelta(seconds=300), "max_per_day": 6}  # fmt: skip
    return module, config, calls, runner  # type: ignore[return-value]


def write_request(directory: Path, **overrides: Any) -> str:
    body = {"terminal_id": "ea-scalping", "action": "restart", "nonce": "a" * 32, "requested_at": NOW.isoformat(),
            "requested_by": "op", **overrides}  # fmt: skip
    (directory / "ea-scalping.request").write_text(json.dumps(body))
    return str(body["nonce"])


def test_a_valid_request_runs_only_the_fixed_command(host: Any, tmp_path: Path) -> None:
    module, config, calls, runner = host
    write_request(config["request_dir"])
    [result] = module.process(config, runner=runner, state_path=tmp_path / "state.json", now=NOW)
    assert result["status"] == "done" and len(calls) == 1
    command = calls[0]
    assert command[:2] == ["docker", "compose"]
    assert command[-8:] == [
        "up",
        "-d",
        "--no-deps",
        "--no-build",
        "--pull",
        "never",
        "--force-recreate",
        "mt5-ea",
    ]
    assert (
        command[-1] == "mt5-ea"
        and "-f" in command
        and "/opt/techi/compose.onprem.mt5-ea-terminal.yaml" in command
    )
    assert not (config["request_dir"] / "ea-scalping.request").exists()
    assert (
        json.loads((config["request_dir"] / "ea-scalping.result").read_text())["status"] == "done"
    )


@pytest.mark.parametrize("overrides", [
    {"action": "exec"}, {"terminal_id": "primary"}, {"nonce": "x; rm -rf /"}, {"service": "mt5"},
])  # fmt: skip
def test_anything_unexpected_is_refused_without_running(
    host: Any, tmp_path: Path, overrides: dict[str, Any]
) -> None:
    module, config, calls, runner = host
    write_request(config["request_dir"], **overrides)
    [result] = module.process(config, runner=runner, state_path=tmp_path / "state.json", now=NOW)
    assert result["status"] == "refused" and calls == []


def test_symlinks_and_rate_limits_are_refused(host: Any, tmp_path: Path) -> None:
    module, config, calls, runner = host
    target = tmp_path / "elsewhere.json"
    target.write_text("{}")
    (config["request_dir"] / "ea-scalping.request").symlink_to(target)
    [refused] = module.process(config, runner=runner, state_path=tmp_path / "state.json", now=NOW)
    assert refused["status"] == "refused" and calls == [] and target.exists()
    write_request(config["request_dir"])
    assert (
        module.process(config, runner=runner, state_path=tmp_path / "state.json", now=NOW)[0][
            "status"
        ]
        == "done"
    )
    write_request(config["request_dir"], nonce="e" * 32)
    limited = module.process(
        config, runner=runner, state_path=tmp_path / "state.json", now=NOW + timedelta(seconds=10)
    )
    assert (
        limited[0]["status"] == "refused"
        and "minimum interval" in limited[0]["detail"]
        and len(calls) == 1
    )


def test_the_host_config_never_lists_primary(tmp_path: Path) -> None:
    module = host_module()
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps({"request_dir": str(tmp_path), "terminals": {"primary": "mt5"}}))
    path.chmod(0o644)
    if os.getuid() != 0:
        with pytest.raises(SystemExit):  # not root-owned (and primary listed)
            module.load_config(path)


# ---------------------------------------------------------------------------- bootstrap (first login via start config)
@pytest.fixture
def rsa_key(tmp_path: Path) -> tuple[Any, Path]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    public = tmp_path / "host.pub"
    public.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                    serialization.PublicFormat.SubjectPublicKeyInfo))  # fmt: skip
    return key, public


def unseal(key: Any, sealed: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    return bytes(key.decrypt(sealed, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(),
                                                   label=None)))  # fmt: skip


def test_the_bootstrap_request_never_holds_a_readable_password(
    tmp_path: Path, rsa_key: tuple[Any, Path]
) -> None:
    import base64

    key, public = rsa_key
    life = TerminalLifecycle(
        str(tmp_path / "lc"), ("ea-scalping",), clock=lambda: NOW, public_key=str(public)
    )
    out = life.bootstrap(
        "ea-scalping", "op", login=12345678, server="ICMarketsSC-Demo", password=b"investor-pw-xyz"
    )
    path = tmp_path / "lc" / "ea-scalping.bootstrap"
    raw = path.read_bytes()
    assert (
        b"investor-pw-xyz" not in raw
        and b"12345678" not in raw
        and oct(path.stat().st_mode)[-3:] == "600"
    )
    body = json.loads(raw)
    plain = json.loads(unseal(key, base64.b64decode(body["sealed"])))
    assert plain == {
        "nonce": out["nonce"],
        "login": 12345678,
        "server": "ICMarketsSC-Demo",
        "password": "investor-pw-xyz",
    }
    assert life.status("ea-scalping")["pending"] is True
    with pytest.raises(ConfigError, match="primary"):
        life.bootstrap("primary", "op", login=1, server="x", password=b"x")


def bootstrap_request(directory: Path, key: Any, public: Path, **plain_overrides: Any) -> str:
    life = TerminalLifecycle(
        str(directory), ("ea-scalping",), clock=lambda: NOW, public_key=str(public)
    )
    out = life.bootstrap(
        "ea-scalping", "op", login=12345678, server="ICMarketsSC-Demo", password=b"investor-pw-xyz"
    )
    if plain_overrides:  # re-seal a tampered credential with the same nonce
        import base64

        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        path = directory / "ea-scalping.bootstrap"
        body = json.loads(path.read_text())
        plain = {"nonce": out["nonce"], "login": 12345678, "server": "ICMarketsSC-Demo", "password": "investor-pw-xyz",
                 **plain_overrides}  # fmt: skip
        body["sealed"] = base64.b64encode(key.public_key().encrypt(json.dumps(plain).encode(), padding.OAEP(
            mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))).decode()  # fmt: skip
        path.write_text(json.dumps(body))
        path.chmod(0o600)
    return str(out["nonce"])


@pytest.fixture
def boot_host(
    host: Any, tmp_path: Path, rsa_key: tuple[Any, Path], monkeypatch: pytest.MonkeyPatch
) -> Any:
    module, config, calls, _ = host
    key, public = rsa_key
    volume = tmp_path / "mt5-ea"
    (volume / "prefix" / "drive_c" / "techi").mkdir(parents=True)
    techi = tmp_path / "opt-techi"
    techi.mkdir()
    (techi / "techi.env").write_text("TECHI_MT5EA_IMAGE=sha256:" + "b" * 64 + "\n")
    monkeypatch.setattr(module, "TECHI", techi)
    config.update(bootstrap={"ea-scalping": {"volume_dir": str(volume), "uid": os.getuid(), "network": "techi_mt5eaegress",
                                             "image_env": "TECHI_MT5EA_IMAGE", "servers": ["ICMarketsSC-Demo"]}},
                  private_key=tmp_path / "unused.key")  # fmt: skip
    seen: dict[str, Any] = {}

    def runner(command: Any) -> subprocess.CompletedProcess[str]:
        command = list(command)
        calls.append(command)
        if command[-3:] == ["sh", "mt5-ea", "/var/lib/techi-mt5/first-login.sh"]:
            ini = volume / "prefix" / "drive_c" / "techi" / "first-login.ini"
            seen["ini"] = ini.read_bytes().decode()
            seen["mode"] = oct(ini.stat().st_mode)[-3:]
            return subprocess.CompletedProcess(command, 0, "noise\nRESULT failed: '<account>': authorization on "
                                               "ICMarketsSC-Demo failed (Invalid account)\n", "")  # fmt: skip
        return subprocess.CompletedProcess(command, 0, "", "")

    return module, config, calls, runner, key, public, volume, seen


def test_bootstrap_runs_stop_first_login_start_and_shreds(boot_host: Any, tmp_path: Path) -> None:
    module, config, calls, runner, key, public, volume, seen = boot_host
    bootstrap_request(config["request_dir"], key, public)
    [result] = module.process(config, runner=runner, state_path=tmp_path / "s.json", now=NOW,
                              decryptor=lambda sealed, _key: unseal(key, sealed))  # fmt: skip
    assert (
        result["action"] == "bootstrap"
        and result["status"] == "failed"
        and "Invalid account" in result["detail"]
    ), result["detail"]
    assert "12345678" not in json.dumps(result) and "investor-pw-xyz" not in json.dumps(result)
    assert [c[-2:] for c in calls] == [
        ["stop", "mt5-ea"],
        ["mt5-ea", "/var/lib/techi-mt5/first-login.sh"],
        ["--force-recreate", "mt5-ea"],
    ]  # stop, first login, start
    run = calls[1]
    assert run[:2] == ["docker", "compose"] and run[-7:] == ["run", "--rm", "--no-deps", "--entrypoint", "sh", "mt5-ea",
                                                             "/var/lib/techi-mt5/first-login.sh"]  # fmt: skip
    assert "investor-pw-xyz" not in " ".join(run)  # never on a command line
    assert (
        seen["mode"] == "600"
        and "Password=investor-pw-xyz\r\n" in seen["ini"]
        and "Server=ICMarketsSC-Demo" in seen["ini"]
        and "KeepPrivate=1\r\n" in seen["ini"]  # the password must survive a normal start
    )
    assert not (volume / "prefix" / "drive_c" / "techi" / "first-login.ini").exists()
    assert (
        not (volume / "first-login.sh").exists()
        and not (config["request_dir"] / "ea-scalping.bootstrap").exists()
    )


@pytest.mark.parametrize("tamper", [{"server": "Real-Srv"}, {"password": "x\r\nLogin=1"}, {"login": "12ab"},
                                    {"nonce": "c" * 32}])  # fmt: skip
def test_bootstrap_refuses_tampered_or_unsafe_credentials(
    boot_host: Any, tmp_path: Path, tamper: dict[str, Any]
) -> None:
    module, config, calls, runner, key, public, _volume, seen = boot_host
    bootstrap_request(config["request_dir"], key, public, **tamper)
    [result] = module.process(config, runner=runner, state_path=tmp_path / "s.json", now=NOW,
                              decryptor=lambda sealed, _key: unseal(key, sealed))  # fmt: skip
    assert result["status"] == "refused" and calls == [] and "ini" not in seen


def test_expired_future_and_replayed_requests_are_refused(host: Any, tmp_path: Path) -> None:
    module, config, calls, runner = host
    state = tmp_path / "state.json"
    write_request(config["request_dir"], requested_at=(NOW - timedelta(minutes=11)).isoformat())
    assert (
        "expired" in module.process(config, runner=runner, state_path=state, now=NOW)[0]["detail"]
    )
    write_request(config["request_dir"], requested_at=(NOW + timedelta(minutes=5)).isoformat())
    assert (
        "expired" in module.process(config, runner=runner, state_path=state, now=NOW)[0]["detail"]
    )
    assert calls == []
    write_request(config["request_dir"], nonce="d" * 32)
    assert module.process(config, runner=runner, state_path=state, now=NOW)[0]["status"] == "done"
    write_request(
        config["request_dir"], nonce="d" * 32
    )  # the same nonce again, after the rate window
    replay = module.process(config, runner=runner, state_path=state, now=NOW + timedelta(minutes=6))
    assert "replayed nonce" in replay[0]["detail"] and len(calls) == 1


def test_the_host_decrypts_with_the_real_openssl(tmp_path: Path, rsa_key: tuple[Any, Path]) -> None:
    """Regression 2026-12-02: a misplaced noqa comment cut '-decrypt -inkey' out of the openssl argv in production."""
    import base64
    import shutil

    from cryptography.hazmat.primitives import serialization

    if shutil.which("openssl") is None:
        pytest.skip("openssl not installed")
    version = subprocess.run(
        ["openssl", "version"], capture_output=True, text=True, check=False
    ).stdout
    if not version.startswith(("OpenSSL 3", "OpenSSL 4")):
        pytest.skip(f"needs OpenSSL 3+ (have: {version.strip()})")
    key, public = rsa_key
    private = tmp_path / "host.key"
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))  # fmt: skip
    private.chmod(0o600)
    life = TerminalLifecycle(
        str(tmp_path / "lc"), ("ea-scalping",), clock=lambda: NOW, public_key=str(public)
    )
    out = life.bootstrap(
        "ea-scalping", "op", login=12345678, server="ICMarketsSC-Demo", password=b"investor-pw-xyz"
    )
    sealed = base64.b64decode(
        json.loads((tmp_path / "lc" / "ea-scalping.bootstrap").read_text())["sealed"]
    )
    plain = json.loads(host_module().openssl_decrypt(sealed, private))
    assert plain == {
        "nonce": out["nonce"],
        "login": 12345678,
        "server": "ICMarketsSC-Demo",
        "password": "investor-pw-xyz",
    }


def test_the_openssl_argv_is_complete() -> None:
    import inspect

    source = inspect.getsource(host_module().openssl_decrypt)
    assert '"-decrypt", "-inkey", str(key)' in source and source.count("# noqa") <= 1


def test_no_comment_hides_part_of_an_argv() -> None:
    """Regression 2026-12-02: two mid-line '# noqa' comments silently cut arguments out of argv lists."""
    import re

    text = (ROOT / "deploy" / "host" / "techi-terminal-lifecycle").read_text()
    for line in text.splitlines():
        comment = line.partition("#")[2]
        assert not re.search(r'"[^"]*"\s*,', comment), (
            f"an argument is hidden in a comment: {line.strip()}"
        )


def test_an_authorized_first_login_saves_through_the_python_api_and_rate_refusals_keep_it(
    boot_host: Any, tmp_path: Path
) -> None:
    module, config, calls, _runner, key, public, volume, seen = boot_host
    techi = volume / "prefix" / "drive_c" / "techi"

    def authorized(command: Any) -> subprocess.CompletedProcess[str]:
        command = list(command)
        calls.append(command)
        if command[-1] == "/var/lib/techi-mt5/first-login.sh":
            seen["saver"] = (techi / "first-login-save.py").read_text()
            return subprocess.CompletedProcess(command, 0, "RESULT authorized; SAVE ok demo\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    bootstrap_request(config["request_dir"], key, public)
    state = tmp_path / "s.json"
    [ok] = module.process(config, runner=authorized, state_path=state, now=NOW,
                          decryptor=lambda sealed, _key: unseal(key, sealed))  # fmt: skip
    assert ok["status"] == "authorized" and "SAVE ok demo" in ok["detail"]
    assert (
        "mt5.initialize(" in seen["saver"] and "print(values" not in seen["saver"]
    )  # never prints the password
    assert not (techi / "first-login-save.py").exists() and not (techi / "first-login.ini").exists()
    bootstrap_request(config["request_dir"], key, public)  # a second click inside the interval
    [late] = module.process(config, runner=authorized, state_path=state, now=NOW + timedelta(seconds=30),
                            decryptor=lambda sealed, _key: unseal(key, sealed))  # fmt: skip
    assert "rate limited" in late["detail"]
    assert (
        json.loads((config["request_dir"] / "ea-scalping.result").read_text())["status"]
        == "authorized"
    )


def test_remember_account_writes_login_and_server_like_primary(tmp_path: Path) -> None:
    """Root cause 2026-12-02: a containerized terminal never writes [Common] Login/Server (abrupt exits)."""
    module = host_module()
    common = tmp_path / "common.ini"
    common.write_bytes(
        b"\xff\xfe"
        + "[Common]\r\nEnvironment=x\r\nLogin=1\r\n[Charts]\r\nMaxBars=5\r\n".encode("utf-16-le")
    )
    module.remember_account(common, os.getuid(), "12345678", "ICMarketsSC-Demo")
    text = common.read_bytes().decode("utf-16")
    assert text.startswith(
        "[Common]\r\nEnvironment=x\r\nLogin=12345678\r\nServer=ICMarketsSC-Demo\r\n[Charts]"
    )
    assert text.count("Login=") == 1 and "MaxBars=5" in text and "Password" not in text
    fresh = tmp_path / "fresh.ini"
    module.remember_account(fresh, os.getuid(), "12345678", "ICMarketsSC-Demo")
    assert (
        fresh.read_bytes()
        .decode("utf-16")
        .startswith("[Common]\r\nLogin=12345678\r\nServer=ICMarketsSC-Demo")
    )


def test_the_account_is_remembered_before_the_terminal_starts(
    boot_host: Any, tmp_path: Path
) -> None:
    module, config, _calls, _runner, key, public, volume, _seen = boot_host
    common = (
        volume / "prefix" / "drive_c" / "Program Files" / "MetaTrader 5" / "Config" / "common.ini"
    )
    common.parent.mkdir(parents=True)
    order: list[str] = []

    def runner(command: Any) -> subprocess.CompletedProcess[str]:
        command = list(command)
        if command[-1] == "/var/lib/techi-mt5/first-login.sh":
            return subprocess.CompletedProcess(command, 0, "RESULT authorized; SAVE ok demo\n", "")
        if command[-1] == "mt5-ea" and "--force-recreate" in command:
            order.append("start:" + ("remembered" if common.exists() else "not yet"))
        return subprocess.CompletedProcess(command, 0, "", "")

    bootstrap_request(config["request_dir"], key, public)
    [ok] = module.process(config, runner=runner, state_path=tmp_path / "s.json", now=NOW,
                          decryptor=lambda sealed, _key: unseal(key, sealed))  # fmt: skip
    assert ok["status"] == "authorized" and order == ["start:remembered"]
    assert "account remembered" in ok["detail"]
    assert "Login=12345678" in common.read_bytes().decode("utf-16")


def test_connection_phases_are_distinct_and_connected_only_when_verified() -> None:
    from maq_api.services.terminal_lifecycle import connection_phase

    now = datetime(2026, 12, 2, 13, 0, tzinfo=UTC)
    recent = {"status": "authorized", "at": (now - timedelta(minutes=2)).isoformat(), "action": "bootstrap",
              "detail": "first login authorized"}  # fmt: skip
    old = {**recent, "at": (now - timedelta(hours=2)).isoformat()}

    def p(
        *,
        bound: bool = True,
        identity: str | None = "unobserved",
        state: str = "unavailable",
        reachable: bool | None = False,
        pending: str | None = None,
        result: dict | None = None,
    ) -> dict:  # type: ignore[type-arg]
        life = {
            "available": True,
            "pending": pending is not None,
            "pending_action": pending,
            "last_result": result,
        }
        return connection_phase(bound=bound, identity={"status": identity, "detail": "d"},
                                monitor={"state": state, "gateway_reachable": reachable, "detail": None},
                                lifecycle=life, now=now)  # fmt: skip

    assert p(pending="restart")["phase"] == "starting_terminal"
    assert p(pending="bootstrap")["phase"] == "authenticating"
    assert p(result=recent)["phase"] == "broker_authorized"
    assert p(result=recent, reachable=True, state="disconnected")["phase"] == "ipc_initializing"
    assert p(result={**recent, "status": "done"})["phase"] == "gateway_connecting"
    assert p(result=old, state="connected", reachable=True)["phase"] == "waiting_for_heartbeat"
    assert p(identity="verified", state="connected", reachable=True)["phase"] == "connected"
    assert (
        p(identity="verified", pending="restart")["phase"] == "connected"
    )  # verified wins, it is observed
    failed = p(
        result={**recent, "status": "failed", "detail": "failed: 'Invalid account' for 12345678"}
    )
    assert (
        failed["phase"] == "failed"
        and "12345678" not in failed["detail"]
        and not failed["in_progress"]
    )
    assert p(identity="mismatch", state="connected", reachable=True)["phase"] == "failed"
    assert p(bound=False)["phase"] == "not_connected"
    assert p(result=old)["phase"] == "not_connected" and not p(result=old)["in_progress"]
    for name in ("starting_terminal", "authenticating", "broker_authorized", "ipc_initializing",
                 "waiting_for_heartbeat"):  # fmt: skip
        assert name in {p(pending="restart")["phase"], p(pending="bootstrap")["phase"], p(result=recent)["phase"],
                        p(result=recent, reachable=True, state="disconnected")["phase"],
                        p(result=old, state="connected", reachable=True)["phase"]}  # fmt: skip
    assert all(p(**kw)["in_progress"] for kw in ({"pending": "restart"}, {"result": recent}))
    assert not p(identity="verified", state="connected", reachable=True)["in_progress"]


def test_primary_phase_comes_from_its_activation_not_a_binding() -> None:
    """Production 2026-12-02: primary showed "Not connected / no account bound" while its active account was live."""
    from maq_api.services.terminal_lifecycle import primary_phase

    now = datetime(2026, 12, 2, 14, 30, tzinfo=UTC)
    active = {"server": "ICMarketsSC-Demo", "login_masked": "*****361"}
    live = {"state": "connected", "heartbeat_age_seconds": 2, "heartbeat_max_age_seconds": 60,
            "identity": {"server": "ICMarketsSC-Demo", "login_masked": "*****361", "account_kind": "demo"}}  # fmt: skip
    phase, check = primary_phase(active=active, monitor=live, transition="idle", now=now)
    assert phase["phase"] == "connected" and check["status"] == "verified"
    other = {**live, "identity": {**live["identity"], "login_masked": "*****999"}}
    assert (
        primary_phase(active=active, monitor=other, transition="idle", now=now)[0]["phase"]
        == "failed"
    )
    stale = {**live, "heartbeat_age_seconds": 300}
    assert (
        primary_phase(active=active, monitor=stale, transition="idle", now=now)[0]["phase"]
        == "waiting_for_heartbeat"
    )
    assert (
        primary_phase(active=None, monitor=live, transition="idle", now=now)[0]["phase"]
        == "not_connected"
    )
    switching = primary_phase(active=active, monitor=live, transition="activating", now=now)[0]
    assert switching["phase"] == "authenticating" and switching["in_progress"]
    assert (
        primary_phase(active=active, monitor=live, transition="degraded", now=now)[0]["phase"]
        == "failed"
    )

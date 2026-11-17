"""H2-F09: gateway secrets from files (the maq_api.secret_files rules, fail closed)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from maq_mt5_gateway import cli
from maq_mt5_gateway.secret_files import MAX_SECRET_BYTES, SecretError, secret_setting

TOKEN = "file-token-0123456789abcdef"


def write(tmp_path: Path, name: str, content: str | bytes) -> str:
    path = tmp_path / name
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    return str(path)


class TestSecretSetting:
    def test_reads_the_file_and_strips_one_newline(self, tmp_path: Path) -> None:
        env = {"X_FILE": write(tmp_path, "x", "s3cret\n")}
        assert secret_setting("X", env=env) == "s3cret"

    def test_environment_value_without_a_file(self) -> None:
        assert secret_setting("X", env={"X": "plain"}) == "plain"
        assert secret_setting("X", env={}) is None

    def test_both_set_is_ambiguous(self, tmp_path: Path) -> None:
        env = {"X": "a", "X_FILE": write(tmp_path, "x", "b")}
        with pytest.raises(SecretError, match="not both"):
            secret_setting("X", env=env)

    @pytest.mark.parametrize(("content", "message"), [
        ("", "empty"), ("\n", "empty"), ("a\nb", "single line"), ("a\0b", "single line"),
        (b"\xff\xfe", "UTF-8"), ("x" * (MAX_SECRET_BYTES + 1), "larger"),
    ])  # fmt: skip
    def test_bad_files_fail_closed(self, tmp_path: Path, content: str | bytes,
                                   message: str) -> None:  # fmt: skip
        env = {"X_FILE": write(tmp_path, "x", content), "X": ""}
        with pytest.raises(SecretError, match=message):
            secret_setting("X", env=env)

    def test_missing_file_never_falls_back(self, tmp_path: Path) -> None:
        with pytest.raises(SecretError, match="cannot be read"):
            secret_setting("X", env={"X_FILE": str(tmp_path / "absent")})
        with pytest.raises(SecretError, match="not a regular file"):
            secret_setting("X", env={"X_FILE": str(tmp_path)})

    def test_require_files_refuses_the_environment(self, tmp_path: Path) -> None:
        with pytest.raises(SecretError, match="refused"):
            secret_setting("X", require_files=True, env={"X": "plain"})
        env = {"X_FILE": write(tmp_path, "x", "s3cret")}
        assert secret_setting("X", require_files=True, env=env) == "s3cret"
        assert secret_setting("X", require_files=True, env={}) is None

    def test_messages_never_contain_the_value(self, tmp_path: Path) -> None:
        env = {"X_FILE": write(tmp_path, "x", "top-secret-value\nline2")}
        with pytest.raises(SecretError) as caught:
            secret_setting("X", env=env)
        assert "top-secret-value" not in str(caught.value)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in ("MAQ_GATEWAY_TOKEN", "MAQ_GATEWAY_TOKEN_FILE", "MAQ_MT5_PASSWORD",
                 "MAQ_MT5_PASSWORD_FILE", "MAQ_GATEWAY_REQUIRE_SECRET_FILES"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


class TestCliSecrets:
    def capture_broker(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
        """Replace the MT5 adapter: record its arguments and stop before any terminal work."""
        seen: dict[str, Any] = {}

        class Stop(Exception):
            pass

        def fake_broker(**kwargs: Any) -> Any:
            seen.update(kwargs)
            raise Stop

        import maq_brokers.mt5

        monkeypatch.setattr(maq_brokers.mt5, "Mt5Broker", fake_broker)
        seen["_stop"] = Stop
        return seen

    def test_token_and_password_come_from_files(self, clean_env: pytest.MonkeyPatch,
                                                tmp_path: Path) -> None:  # fmt: skip
        clean_env.setenv("MAQ_GATEWAY_TOKEN_FILE", write(tmp_path, "t", TOKEN + "\n"))
        clean_env.setenv("MAQ_MT5_PASSWORD_FILE", write(tmp_path, "p", "demo-pass\n"))
        seen = self.capture_broker(clean_env)
        with pytest.raises(seen["_stop"]):
            cli.main(["--require-secret-files"])
        assert seen["password"] == "demo-pass"

    def test_portable_flag_reaches_the_broker(self, clean_env: pytest.MonkeyPatch,
                                              tmp_path: Path) -> None:  # fmt: skip
        clean_env.setenv("MAQ_GATEWAY_TOKEN_FILE", write(tmp_path, "t", TOKEN))
        seen = self.capture_broker(clean_env)
        with pytest.raises(seen["_stop"]):
            cli.main(["--portable", "--terminal", "C:\\MT5\\terminal64.exe"])
        assert seen["portable"] is True and seen["terminal_path"] == "C:\\MT5\\terminal64.exe"

    def test_mt5_timeout_reaches_the_broker(self, clean_env: pytest.MonkeyPatch,
                                            tmp_path: Path) -> None:  # fmt: skip
        clean_env.setenv("MAQ_GATEWAY_TOKEN_FILE", write(tmp_path, "t", TOKEN))
        seen = self.capture_broker(clean_env)
        with pytest.raises(seen["_stop"]):
            cli.main(["--mt5-timeout-ms", "120000"])
        assert seen["timeout_ms"] == 120_000

    @pytest.mark.parametrize("value", ["999", "600001"])
    def test_mt5_timeout_is_bounded(self, clean_env: pytest.MonkeyPatch, tmp_path: Path,
                                    value: str) -> None:  # fmt: skip
        clean_env.setenv("MAQ_GATEWAY_TOKEN_FILE", write(tmp_path, "t", TOKEN))
        assert cli.main(["--mt5-timeout-ms", value]) == 2

    def test_require_files_refuses_an_environment_token(
        self, clean_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        clean_env.setenv("MAQ_GATEWAY_TOKEN", TOKEN)
        assert cli.main(["--require-secret-files"]) == 2
        err = capsys.readouterr().err
        assert "MAQ_GATEWAY_TOKEN_FILE" in err and TOKEN not in err

    def test_require_files_default_comes_from_the_environment(
        self, clean_env: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        clean_env.setenv("MAQ_GATEWAY_REQUIRE_SECRET_FILES", "1")
        clean_env.setenv("MAQ_GATEWAY_TOKEN_FILE", write(tmp_path, "t", TOKEN))
        clean_env.setenv("MAQ_MT5_PASSWORD", "from-env")
        assert cli.main([]) == 2  # the password from the environment is refused

    def test_missing_token_file_stops_with_2(self, clean_env: pytest.MonkeyPatch,
                                             tmp_path: Path) -> None:  # fmt: skip
        clean_env.setenv("MAQ_GATEWAY_TOKEN_FILE", str(tmp_path / "absent"))
        clean_env.setenv("MAQ_GATEWAY_TOKEN", "")
        assert cli.main([]) == 2

    def test_short_token_from_a_file_is_refused(self, clean_env: pytest.MonkeyPatch,
                                                tmp_path: Path) -> None:  # fmt: skip
        clean_env.setenv("MAQ_GATEWAY_TOKEN_FILE", write(tmp_path, "t", "short"))
        assert cli.main([]) == 2

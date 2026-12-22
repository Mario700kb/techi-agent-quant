"""R5-B5: promoting a restored database is a dry run unless confirmed, and never drops data."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence

import pytest

from deploy.techi_ops import promote
from deploy.techi_ops.common import OpsError, Refused, Result
from deploy.techi_ops.promote import Promotion

ANCHOR = "42 " + "ab" * 32
COMPOSE = ["docker", "compose"]


class FakeRunner:
    def __init__(self, outputs: dict[str, str] | None = None, fail_on: str | None = None) -> None:
        self.calls: list[list[str]] = []
        self.outputs = outputs or {}
        self.fail_on = fail_on

    def __call__(self, args: Sequence[str]) -> Result:
        self.calls.append(list(args))
        text = " ".join(args)
        if self.fail_on and self.fail_on in text:
            return Result(1, "", "boom")
        for needle, out in self.outputs.items():
            if needle in text:
                return Result(0, out, "")
        return Result(0, "", "")


OK = {"FROM pg_database": "1", "pg_stat_activity": "0"}


def test_dry_run_runs_nothing_and_shows_the_plan() -> None:
    runner = FakeRunner()
    result = Promotion(COMPOSE, "techi_restore", ANCHOR, run=runner, stamp="S").execute(False, None)
    assert runner.calls == []
    assert result["dry_run"] is True and result["parked_as"] == "techi_pre_promote_s"
    assert not any("DROP" in c.upper() for c in result["commands"])
    assert any("verify-config --anchor" in c for c in result["commands"])


def test_apply_needs_the_exact_confirmation() -> None:
    runner = FakeRunner(OK)
    for confirm in (None, "yes", "PROMOTE techi_restore"):
        with pytest.raises(Refused, match="PROMOTE techi_restore TO techi"):
            Promotion(COMPOSE, "techi_restore", ANCHOR, run=runner).execute(True, confirm)
    assert runner.calls == []


def test_apply_order_checks_before_any_change() -> None:
    runner = FakeRunner(OK)
    result = Promotion(COMPOSE, "techi_restore", ANCHOR, run=runner, stamp="S").execute(
        True, "PROMOTE techi_restore TO techi"
    )
    texts = [" ".join(c) for c in runner.calls]
    first_change = next(i for i, t in enumerate(texts) if "stop api" in t or t.endswith("stop api"))
    assert any("verify-config" in t for t in texts[:first_change])
    rename_live = next(i for i, t in enumerate(texts) if 'RENAME TO "techi_pre_promote_s"' in t)
    rename_restore = next(
        i for i, t in enumerate(texts) if '"techi_restore" RENAME TO "techi"' in t
    )
    assert rename_live < rename_restore
    assert not any("DROP" in t.upper() for t in texts)
    assert result["done"][-1] == "api ready"


def test_a_failed_anchor_check_changes_nothing() -> None:
    runner = FakeRunner(OK, fail_on="verify-config")
    with pytest.raises(OpsError, match="audit chain"):
        Promotion(COMPOSE, "techi_restore", ANCHOR, run=runner).execute(
            True, "PROMOTE techi_restore TO techi"
        )
    assert not any("RENAME" in " ".join(c) or c[-2:] == ["stop", "api"] for c in runner.calls)


def test_connected_sessions_stop_before_renaming() -> None:
    runner = FakeRunner({"FROM pg_database": "1", "pg_stat_activity": "2"})
    with pytest.raises(OpsError, match="2 session"):
        Promotion(COMPOSE, "techi_restore", ANCHOR, run=runner).execute(
            True, "PROMOTE techi_restore TO techi"
        )
    assert not any("RENAME" in " ".join(c) for c in runner.calls)


def test_missing_restored_database_changes_nothing() -> None:
    runner = FakeRunner({"FROM pg_database": ""})
    with pytest.raises(OpsError, match="does not exist"):
        Promotion(COMPOSE, "techi_restore", ANCHOR, run=runner).execute(
            True, "PROMOTE techi_restore TO techi"
        )
    assert len(runner.calls) == 1


@pytest.mark.parametrize("name", ["techi", "postgres", "template1", "Techi", "a;drop", "x y", ""])
def test_unsafe_names_are_refused(name: str) -> None:
    with pytest.raises(Refused):
        Promotion(COMPOSE, name, ANCHOR)


@pytest.mark.parametrize("anchor", ["", "42", "42 xyz", "x " + "a" * 64])
def test_bad_anchor_is_refused(anchor: str) -> None:
    with pytest.raises(Refused):
        Promotion(COMPOSE, "techi_restore", anchor)


def test_the_running_stack_is_used_and_nothing_recreates_the_database(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "TECHI_COMPOSE_OVERLAYS", "compose.onprem.yaml compose.onprem.db-app-role.yaml"
    )
    monkeypatch.setenv("TECHI_EXTRA_ENV_FILES", "/etc/techi/external-npm.env")
    args = ["--restored", "techi_restore", "--anchor", ANCHOR]
    assert promote.main(args, FakeRunner()) == 0
    commands = json.loads(capsys.readouterr().out)["commands"]
    compose = [c for c in commands if c.startswith("docker compose")]
    prefix = ("docker compose --project-directory /opt/techi --env-file /opt/techi/techi.env --env-file "
              "/etc/techi/external-npm.env -f /opt/techi/compose.yaml -f /opt/techi/compose.onprem.yaml "
              "-f /opt/techi/compose.onprem.db-app-role.yaml ")  # fmt: skip
    assert compose and all(c.startswith(prefix) for c in compose)
    assert not any("linode" in c for c in commands)
    for command in compose:
        if " run " in command or " up " in command:
            assert "--no-deps" in command
    order = [next(i for i, c in enumerate(commands) if needle in c) for needle in
             ("--no-deps migrate", "techi-dbroles --container techi-postgres-1 apply", " verify --password-file",
              " up -d --no-deps --no-build --pull never --wait", "maq-api ready", "check-api")]  # fmt: skip
    # the first "maq-api ready" is the readiness of the started api: the checks call `migrate ready`
    assert order == sorted(order)


def test_without_the_stack_layout_it_refuses(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    args = ["--restored", "techi_restore", "--anchor", ANCHOR]
    monkeypatch.delenv("TECHI_COMPOSE_OVERLAYS", raising=False)
    assert promote.main(args, FakeRunner()) == 2 and "compose-stack.env" in capsys.readouterr().err
    monkeypatch.setenv("TECHI_COMPOSE_OVERLAYS", "../evil.yaml")
    assert promote.main(args, FakeRunner()) == 2


def test_a_running_research_worker_changes_nothing() -> None:
    runner = FakeRunner({**OK, "docker ps": "0123456789ab"})
    with pytest.raises(OpsError, match="research worker still runs"):
        Promotion(COMPOSE, "techi_restore", ANCHOR, run=runner).execute(
            True, "PROMOTE techi_restore TO techi"
        )
    assert not any("RENAME" in " ".join(c) or c[-2:] == ["stop", "api"] for c in runner.calls)


def test_a_failure_after_the_promotion_names_both_databases() -> None:
    runner = FakeRunner(OK, fail_on="run --rm -T --no-deps migrate")
    with pytest.raises(OpsError, match=r"after the promotion.*techi_pre_promote_s"):
        Promotion(COMPOSE, "techi_restore", ANCHOR, run=runner, stamp="S").execute(
            True, "PROMOTE techi_restore TO techi"
        )
    assert not any("up -d" in " ".join(c) for c in runner.calls)


def test_commands_get_no_stdin() -> None:
    from deploy.techi_ops.common import run_command

    result = run_command([sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"])
    assert result.stdout.strip() == "''"


def test_cli_default_is_a_dry_run(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TECHI_COMPOSE_OVERLAYS", "compose.onprem.yaml")
    runner = FakeRunner()
    assert promote.main(["--restored", "techi_restore", "--anchor", ANCHOR], runner) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True and runner.calls == []
    assert promote.main(["--restored", "techi_restore", "--anchor", ANCHOR, "--apply"], runner) == 2


class SecondRenameFails(FakeRunner):
    def __init__(self, undo_ok: bool) -> None:
        super().__init__(OK)
        self.undo_ok = undo_ok

    def __call__(self, args: Sequence[str]) -> Result:
        text = " ".join(args)
        self.calls.append(list(args))
        if '"techi_restore" RENAME TO "techi"' in text:
            return Result(1, "", "database is being accessed")
        if 'RENAME TO "techi"' in text and "techi_pre_promote" in text:
            return Result(0 if self.undo_ok else 1, "", "")
        return FakeRunner(OK)(args)


def test_failed_second_rename_renames_the_live_database_back() -> None:
    runner = SecondRenameFails(undo_ok=True)
    with pytest.raises(OpsError, match="rolled back"):
        Promotion(COMPOSE, "techi_restore", ANCHOR, run=runner, stamp="S").execute(
            True, "PROMOTE techi_restore TO techi"
        )
    renames = [c[-1] for c in runner.calls if "RENAME" in c[-1]]
    assert renames == [
        'ALTER DATABASE "techi" RENAME TO "techi_pre_promote_s"',
        'ALTER DATABASE "techi_restore" RENAME TO "techi"',
        'ALTER DATABASE "techi_pre_promote_s" RENAME TO "techi"',
    ]
    assert not any(
        "up -d api" in " ".join(c) or "DROP" in " ".join(c).upper() for c in runner.calls
    )


def test_failed_compensation_says_exactly_what_to_do() -> None:
    runner = SecondRenameFails(undo_ok=False)
    with pytest.raises(OpsError, match=r"there is no `techi` database now\. Manual step"):
        Promotion(COMPOSE, "techi_restore", ANCHOR, run=runner, stamp="S").execute(
            True, "PROMOTE techi_restore TO techi"
        )


def test_psql_authenticates_inside_the_container_and_passes_the_sql_as_an_argument() -> None:
    # LAB 2026-12-22: PostgreSQL asks for a password on every connection, so a plain psql failed
    command = Promotion(COMPOSE, "techi_restore", ANCHOR, stamp="S").psql("SELECT 1")
    shell = command[command.index("-c") + 1]
    assert 'PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"' in shell
    assert "SELECT" not in shell
    assert command[-2:] == ["psql", "SELECT 1"]

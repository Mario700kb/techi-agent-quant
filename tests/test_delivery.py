"""Component-aware delivery planning (tools/release/delivery.py) and the host executor (deploy/techi_ops/deploy.py)."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("delivery", ROOT / "tools/release/delivery.py")
assert spec and spec.loader
delivery = importlib.util.module_from_spec(spec)
sys.modules["delivery"] = delivery  # dataclasses resolve their module by name
spec.loader.exec_module(delivery)

from deploy.techi_ops import deploy  # noqa: E402
from deploy.techi_ops.common import Result  # noqa: E402


def plan(*files: str) -> dict[str, Any]:
    return dict(delivery.make_plan(list(files)).as_dict())


def test_a_ui_change_is_fast_and_recreates_only_the_api() -> None:
    p = plan("dashboard/src/pages/Overview.tsx")
    assert p["qa_level"] == "FAST" and p["recreate"] == ["api"]
    assert {"postgres", "mt5", "proxy"} <= set(p["untouched"])
    assert not any("migrate" in s for s in p["steps"])


def test_security_boundary_escalates_to_critical() -> None:
    for path in ("dashboard/src/pages/Security.tsx", "packages/maq-api/src/maq_api/security/auth.py",
                 "packages/maq-api/src/maq_api/permissions.py", "uv.lock", "deploy/techi_ops/dbroles.py",
                 "packages/maq-core/src/maq_core/safety.py", "packages/maq-risk/src/maq_risk/kernel.py"):  # fmt: skip
        assert plan(path)["qa_level"] == "CRITICAL", path


def test_migrations_run_only_when_a_migration_changed() -> None:
    assert any(
        "migrate job" in s
        for s in plan("packages/maq-api/src/maq_api/db/migrations/versions/x.py")["steps"]
    )
    assert not any(
        "migrate" in s for s in plan("packages/maq-api/src/maq_api/routes/system.py")["steps"]
    )
    assert any("dbroles apply" in s for s in plan("deploy/techi_ops/dbroles.py")["steps"])


def test_docs_tests_and_dev_never_deploy() -> None:
    p = plan("docs/RELEASE_STATUS.md", "dev/compose.yaml", "packages/maq-api/tests/test_auth.py")
    assert p["steps"] == ["nothing to build or deploy"] and p["recreate"] == []


def test_gateway_only_for_its_own_inputs_and_shared_packages_are_flagged() -> None:
    assert plan("services/mt5-gateway/src/maq_mt5_gateway/app.py")["recreate"] == ["mt5"]
    shared = plan("packages/maq-core/src/maq_core/domain.py")
    assert shared["recreate"] == ["api"] and shared["warnings"]


def test_test_selection_adds_area_suites_and_frontend_related() -> None:
    commands = delivery.select_tests(["dashboard/src/lib/webauthn.ts"])
    assert "packages/maq-api/tests/test_passkeys.py" in commands["python"]
    assert commands["web"][:3] == ["npx", "vitest", "related"] and "typecheck" in commands
    assert delivery.select_tests(["uv.lock"])["python"][-2:] == ["packages/maq-api", "tests"]


def test_evidence_is_reused_only_for_identical_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(delivery, "LEDGER", tmp_path / "ledger.jsonl")
    key = delivery.evidence_key(["x"], ["tools/release/delivery.py"])
    assert delivery.reused(key) is None
    (tmp_path / "ledger.jsonl").write_text(f'{{"key": "{key}", "ok": true, "ts": "t"}}\n')
    assert (
        delivery.reused(key) and delivery.evidence_key(["y"], ["tools/release/delivery.py"]) != key
    )


class TestEvidenceKeyP106:
    """P1-06: a lock, interpreter, fixture, non-Python package file, environment or --from change is a new key."""

    @pytest.fixture
    def tree(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        for name, text in {
            "uv.lock": "lock-1",
            "pyproject.toml": "[project]",
            "tests/conftest.py": "# conftest",
            "tests/fixtures/prices.csv": "1,2",
            "tests/test_a.py": "def test_a(): ...",
            "packages/maq-x/src/maq_x/mod.py": "x = 1",
            "packages/maq-x/src/maq_x/schema.sql": "select 1",
            "packages/maq-x/src/maq_x/__pycache__/mod.pyc": "noise",
        }.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        monkeypatch.setattr(delivery, "ROOT", tmp_path)
        for name in ("MAQ_TEST_FLAG", "TECHI_TEST_FLAG", "TZ", "PYTHONHASHSEED", "UV_PYTHON"):
            monkeypatch.delenv(name, raising=False)
        return tmp_path

    def key(self, **kwargs: Any) -> str:
        files = ["packages/maq-x/src/maq_x/mod.py", "tests/test_a.py"]
        inputs = files + delivery.package_roots(files)
        return str(delivery.evidence_key(["pytest"], inputs, kwargs.get("base", "base-sha")))

    def test_the_same_inputs_give_the_same_key_and_caches_are_ignored(self, tree: Path) -> None:
        first = self.key()
        (tree / "packages/maq-x/src/maq_x/__pycache__/mod.pyc").write_text("other noise")
        assert self.key() == first

    @pytest.mark.parametrize(
        "path",
        [
            "uv.lock",
            "pyproject.toml",
            "tests/conftest.py",
            "tests/fixtures/prices.csv",
            "packages/maq-x/src/maq_x/schema.sql",
        ],
    )
    def test_a_lock_config_fixture_or_non_python_package_file_invalidates_the_key(
        self, tree: Path, path: str
    ) -> None:
        before = self.key()
        (tree / path).write_text("changed")
        assert self.key() != before

    def test_a_new_fixture_or_conftest_invalidates_the_key(self, tree: Path) -> None:
        before = self.key()
        (tree / "tests/fixtures/new.json").write_text("{}")
        after_fixture = self.key()
        (tree / "packages/maq-x/tests").mkdir(parents=True)
        (tree / "packages/maq-x/tests/conftest.py").write_text("# new")
        assert len({before, after_fixture, self.key()}) == 3

    def test_the_interpreter_environment_and_from_ref_are_part_of_the_key(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        before = self.key()
        assert self.key(base="other-sha") != before
        with monkeypatch.context() as other:  # not undo(): that would also bring back the variables the fixture removed (TZ)
            other.setattr(delivery.sys, "version", "3.99.0 (fake)")
            assert self.key() != before
        assert self.key() == before
        monkeypatch.setenv("MAQ_TEST_FLAG", "1")
        with_env = self.key()
        monkeypatch.setenv("MAQ_TEST_FLAG", "2")
        assert len({before, with_env, self.key()}) == 3
        monkeypatch.delenv("MAQ_TEST_FLAG")
        monkeypatch.setenv("UNRELATED_NAME", "x")  # variables outside the list do not matter
        assert self.key() == before

    def test_env_values_are_hashed_never_stored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TECHI_TEST_FLAG", "super-secret")
        assert "super-secret" not in json.dumps(delivery.evidence_context("b"))

    def test_a_stale_pass_is_not_reused_after_a_lock_change(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(delivery, "LEDGER", tree / "ledger.jsonl")
        key = self.key()
        (tree / "ledger.jsonl").write_text(json.dumps({"key": key, "ok": True, "ts": "t"}) + "\n")
        assert delivery.reused(self.key())
        (tree / "uv.lock").write_text("lock-2")
        assert delivery.reused(self.key()) is None

    def test_ref_sha_resolves_commits_and_degrades_outside_a_repository(self) -> None:
        assert re.fullmatch(r"[0-9a-f]{40}", delivery.ref_sha("HEAD"))
        assert delivery.ref_sha("no-such-ref-xyz") == "unresolved"

    def test_run_qa_passes_the_from_sha_to_the_key(
        self, tree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        keys: list[str] = []
        monkeypatch.setattr(delivery, "LEDGER", tree / "ledger.jsonl")
        monkeypatch.setattr(delivery, "reused", lambda key: keys.append(key))
        monkeypatch.setattr(
            delivery, "select_tests", lambda files, full=False: {"python": ["true"]}
        )
        monkeypatch.setattr(
            delivery.subprocess, "run", lambda *a, **k: argparse.Namespace(returncode=0)
        )
        files = ["packages/maq-x/src/maq_x/mod.py"]
        plan_ = delivery.make_plan(files)
        assert (
            delivery.run_qa(files, plan_, "sha-1") == 0
            and delivery.run_qa(files, plan_, "sha-2") == 0
        )
        assert len(keys) == 2 and keys[0] != keys[1]


def test_full_scope_is_a_lock_change_or_the_flag() -> None:
    assert delivery.full_suite(["uv.lock"]) and not delivery.full_suite(
        ["dashboard/src/pages/A.tsx"]
    )
    assert delivery.select_tests(["dashboard/src/pages/A.tsx"], full=True)["python"][-2:] == [
        "packages/maq-api",
        "tests",
    ]
    assert delivery.select_tests([], full=True)["web"] == ["npx", "vitest", "run"]


def test_the_levels_and_their_triggers_are_documented_in_help_and_the_runbook(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        delivery.main(["--help"])
    text = capsys.readouterr().out
    runbook = (ROOT / "deploy/runbooks/delivery-and-release.md").read_text()
    for level in ("FAST", "STANDARD", "CRITICAL", "FULL"):
        assert f"* {level}:" in text and level in runbook
    assert "from" in text and "conftest.py" in text and "uv.lock" in text


def test_edge_inputs_plan_the_edge_image_and_the_gateway_names_its_release_image() -> None:
    edge = plan("docker/edge/Dockerfile")
    assert edge["images"] == ["edge"] and any("--image edge" in s for s in edge["steps"])
    assert any("--image mt5" in s for s in plan("docker/mt5/Dockerfile")["steps"])
    assert plan("docker/caddy/Caddyfile")["images"] == []


# ---------------------------------------------------------------------------- host executor
OLD = "sha256:" + "a" * 64
NEW = "sha256:" + "b" * 64


def test_new_env_changes_only_the_image_and_keys() -> None:
    env = deploy.new_env(
        f"A=1\nTECHI_API_IMAGE={OLD}\nMAQ_API_PASSKEYS=1\n", NEW, {"MAQ_API_PASSKEYS": "0"}
    )
    assert env == f"A=1\nTECHI_API_IMAGE={NEW}\nMAQ_API_PASSKEYS=0\n"


def test_rendered_diff_must_contain_only_the_requested_change() -> None:
    before = f"services:\n  api:\n    image: {OLD}\n  db:\n    image: postgres\n"
    assert deploy.unexpected_changes(before, before.replace(OLD, NEW), NEW, {}) == []
    worse = before.replace(OLD, NEW).replace("image: postgres", "image: postgres:19")
    assert deploy.unexpected_changes(before, worse, NEW, {}) == ["image: postgres:19"]


def test_refusals() -> None:
    with pytest.raises(deploy.Refused):
        deploy.services_for(None, {"TECHI_EDGE_IP": "1.2.3.4"})
    args = argparse.Namespace(
        label="x1", api_image=None, set=["MAQ_API_SESSION_KEY=x"], migrate=False, execute=False
    )
    with pytest.raises(deploy.Refused, match="secrets stay file secrets"):
        deploy.apply(args)
    args = argparse.Namespace(label="x1", api_image="latest", set=[], migrate=False, execute=False)
    with pytest.raises(deploy.Refused, match="sha256"):
        deploy.apply(args)


def test_dry_run_plans_api_only_and_runs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "stack.env").write_text(
        'TECHI_COMPOSE_OVERLAYS="compose.onprem.yaml"\nTECHI_EXTRA_ENV_FILES=""\n'
    )
    (tmp_path / "techi.env").write_text(f"TECHI_API_IMAGE={OLD}\n")
    monkeypatch.setattr(deploy, "STACK_ENV", tmp_path / "stack.env")
    monkeypatch.setattr(deploy, "ENV", tmp_path / "techi.env")
    calls: list[list[str]] = []
    lines: list[str] = []

    def runner(command: Any) -> Result:
        calls.append(list(command))
        return Result(0, "", "")

    args = argparse.Namespace(label="a7-rc8", api_image=NEW, set=[], migrate=False, execute=False)
    assert deploy.apply(args, runner=runner, out=lines.append) == 0
    assert calls == []  # a dry run executes nothing
    text = "\n".join(lines)
    assert (
        "recreate: api (" in text
        and "postgres, proxy, mt5 untouched" in text
        and "migrate" not in text
    )


def test_api_stack_keys_recreate_only_the_api_and_render_as_the_api_variable() -> None:
    assert deploy.services_for(None, {"TECHI_AI_PROMPT_CACHE": "1"}) == ["api"]
    before = 'services:\n  api:\n    environment:\n      MAQ_API_AI_PROMPT_CACHE: "0"\n'
    after = before.replace('"0"', '"1"')
    assert deploy.unexpected_changes(before, after, None, {"TECHI_AI_PROMPT_CACHE": "1"}) == []
    assert deploy.unexpected_changes(before, after, None, {"TECHI_AI_COMPACT_CONTEXT": "1"}) != []


def test_the_research_store_overlay_may_add_only_its_read_only_bind(tmp_path: Path) -> None:
    """OD-09: exactly one env key and one read-only bind of the research store; any other mount is a surprise."""
    keys = deploy.REVIEWED_OVERLAYS["compose.onprem.research-store.yaml"]
    before = "services:\n  api:\n    environment:\n      MAQ_API_X: a\n    volumes:\n      - api_state:/var/lib/techi/state\n"
    after = before.replace(
        "      MAQ_API_X: a\n",
        "      MAQ_API_X: a\n      MAQ_RESEARCH_STORE_DIR: /var/lib/techi/research-store\n",
    )
    after += ("      - type: bind\n        source: /srv/techi/research-store\n        target: /var/lib/techi/research-store\n"
              "        read_only: true\n        bind:\n          create_host_path: false\n")  # fmt: skip
    assert deploy.unexpected_changes(before, after, None, {}, keys) == []
    rendered = (ROOT / "compose.onprem.research-store.yaml").read_text()
    assert "read_only: true" in rendered and "/srv/techi/research-store" in rendered
    for bad in ("source: /var/run/docker.sock", "target: /host", "read_only: false"):
        assert deploy.unexpected_changes(before, after + f"        {bad}\n", None, {}, keys) == [
            bad
        ]
    writable = after.replace("source: /srv/techi/research-store", "source: /etc")
    assert deploy.unexpected_changes(before, writable, None, {}, keys) == ["source: /etc"]


def test_the_backup_status_overlay_may_add_only_its_read_only_bind() -> None:
    """Option A (2026-12-10): one env key and one read-only bind of the status directory; nothing else."""
    keys = deploy.REVIEWED_OVERLAYS["compose.onprem.backup-status.yaml"]
    before = "services:\n  api:\n    environment:\n      MAQ_API_X: a\n    volumes:\n      - api_state:/var/lib/techi/state\n"
    after = before.replace(
        "      MAQ_API_X: a\n",
        "      MAQ_API_X: a\n      MAQ_BACKUP_STATUS_FILE: /run/techi-backup-status/status.json\n",
    )
    after += ("      - type: bind\n        source: /var/lib/techi-backup-status\n        target: /run/techi-backup-status\n"
              "        read_only: true\n        bind:\n          create_host_path: false\n")  # fmt: skip
    assert deploy.unexpected_changes(before, after, None, {}, keys) == []
    rendered = (ROOT / "compose.onprem.backup-status.yaml").read_text()
    assert "read_only: true" in rendered and "source: /var/lib/techi-backup-status" in rendered
    for bad in ("source: /var/backups/techi", "read_only: false", "target: /host"):
        assert deploy.unexpected_changes(before, after + f"        {bad}\n", None, {}, keys) == [
            bad
        ]


def test_a_reviewed_overlay_may_add_only_its_own_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = deploy.REVIEWED_OVERLAYS["compose.onprem.research.yaml"]
    before = "services:\n  api:\n    environment:\n      MAQ_API_X: a\n"
    after = before + "      MAQ_RESEARCH_EVIDENCE_DIR: /var/lib/techi/state/research-evidence\n"
    assert deploy.unexpected_changes(before, after, None, {}, keys) == []
    assert (
        deploy.unexpected_changes(before, after + "    volumes:\n      - /:/host\n", None, {}, keys)
        != []
    )
    assert (
        deploy.unexpected_changes(before, after, None, {}) != []
    )  # without the overlay it is a surprise
    (tmp_path / "stack.env").write_text(
        'TECHI_COMPOSE_OVERLAYS="compose.onprem.yaml"\nTECHI_EXTRA_ENV_FILES=""\n'
    )
    (tmp_path / "techi.env").write_text(f"TECHI_API_IMAGE={OLD}\n")
    monkeypatch.setattr(deploy, "STACK_ENV", tmp_path / "stack.env")
    monkeypatch.setattr(deploy, "ENV", tmp_path / "techi.env")
    monkeypatch.setattr(deploy, "TECHI", tmp_path)
    ns = {"label": "a4-store", "api_image": None, "set": [], "migrate": False, "execute": False}
    with pytest.raises(deploy.Refused, match="not a reviewed overlay"):
        deploy.apply(argparse.Namespace(**ns, add_overlay="compose.onprem.evil.yaml"))
    with pytest.raises(deploy.Refused, match="not installed"):
        deploy.apply(argparse.Namespace(**ns, add_overlay="compose.onprem.research.yaml"))
    (tmp_path / "compose.onprem.research.yaml").write_text("services: {}\n")
    lines: list[str] = []
    assert (
        deploy.apply(
            argparse.Namespace(**ns, add_overlay="compose.onprem.research.yaml"), out=lines.append
        )
        == 0
    )
    text = "\n".join(lines)
    assert "overlay: add compose.onprem.research.yaml" in text and "recreate: api (" in text
    assert (
        "compose.onprem.research.yaml" not in (tmp_path / "stack.env").read_text()
    )  # a dry run changes nothing
    (tmp_path / "stack.env").write_text(
        'TECHI_COMPOSE_OVERLAYS="compose.onprem.yaml compose.onprem.research.yaml"\nTECHI_EXTRA_ENV_FILES=""\n'
    )
    with pytest.raises(deploy.Refused, match="already part of the stack"):
        deploy.apply(argparse.Namespace(**ns, add_overlay="compose.onprem.research.yaml"))


# ---------------------------------------------------------------------- P0-01 worker code provenance
WORKER_SHA = "a" * 64


def _worker_runner(
    mounts: list[dict[str, str]], label: str = WORKER_SHA, running: str = WORKER_SHA
) -> Any:
    def runner(command: Any) -> Result:
        text = " ".join(command)
        if "{{json .Mounts}}" in text:
            return Result(0, json.dumps(mounts), "")
        if "{{.Image}}" in text:
            return Result(0, "sha256:" + "b" * 64 + "\n", "")
        if "image inspect" in text:
            return Result(0, label + "\n", "")
        if "sha256sum" in text:
            return Result(0, f"{running}  /opt/research-worker/research_worker.py\n", "")
        return Result(1, "", "unexpected")

    return runner


def _verify(runner: Any) -> tuple[int, str]:
    lines: list[str] = []
    code = deploy.verify_worker(
        argparse.Namespace(container="worker-1"), runner=runner, out=lines.append
    )
    return code, "\n".join(lines)


def test_verify_worker_passes_when_the_image_code_runs_and_nothing_is_mounted_over_it() -> None:
    other = [{"Type": "bind", "Destination": "/srv/techi/research-store"}]
    code, text = _verify(_worker_runner(other))
    assert code == 0 and text.startswith("OK")


@pytest.mark.parametrize(
    "destination", ["/opt/research-worker", "/opt/research-worker/limits.json"]
)
def test_verify_worker_fails_on_a_mount_at_the_code_path(destination: str) -> None:
    code, text = _verify(_worker_runner([{"Type": "bind", "Destination": destination}]))
    assert code == 1 and "mount shadows" in text


def test_verify_worker_fails_when_the_running_code_differs_from_the_image_label() -> None:
    code, text = _verify(_worker_runner([], running="c" * 64))
    assert code == 1 and "differs from the image label" in text


@pytest.mark.parametrize("label", ["", "<no value>", "unknown"])
def test_verify_worker_fails_without_a_valid_code_label(label: str) -> None:
    code, text = _verify(_worker_runner([], label=label))
    assert code == 1 and "label" in text


@pytest.mark.parametrize("payload", ['"text"', "[1, 2]", '{"Destination": "/x"}', "not json"])
def test_verify_worker_fails_cleanly_on_a_malformed_mount_list(payload: str) -> None:
    def runner(command: Any) -> Result:
        return Result(0, payload if "{{json .Mounts}}" in " ".join(command) else "", "")

    code, text = _verify(runner)
    assert code == 1 and "unreadable mount list" in text


def test_worker_deploy_files_are_planned_as_a_worker_image_rebuild_not_host_tooling() -> None:
    p = plan("deploy/research-worker/research_worker.py")
    assert p["components"] == {"research_engine": 1}
    assert any("worker" in s and "build" in s for s in p["steps"])
    assert not any("host tooling" in s for s in p["steps"])
    assert plan("compose.research-worker.yaml")["components"] == {"research_engine": 1}
    assert plan("deploy/research-worker/README.md")["components"] == {"docs": 1}
    assert "host_tooling" in plan("deploy/techi_ops/monitor.py")["components"]


def test_maq_api_code_the_worker_imports_plans_a_worker_rebuild() -> None:
    p = plan("packages/maq-api/src/maq_api/research/campaigns.py")
    assert any("research worker image" in s for s in p["steps"])
    assert any("recreate the research worker" in s for s in p["steps"])
    assert p["recreate"] == ["api"]
    q = plan("packages/maq-api/src/maq_api/routes/research_learning.py")
    assert not any("worker" in s for s in q["steps"])


def test_verify_worker_fails_when_the_container_cannot_be_inspected() -> None:
    code, text = _verify(lambda _command: Result(1, "", "no such container"))
    assert code == 1 and "cannot inspect" in text


def test_the_worker_compose_file_binds_no_host_code_and_the_dockerfile_keeps_the_sandbox_last() -> (
    None
):
    compose = (ROOT / "compose.research-worker.yaml").read_text()
    assert "target: /opt/research-worker" not in compose  # P0-01: no host bind-mount over the code
    assert 'entrypoint: ["python", "/opt/research-worker/research_worker.py"]' in compose
    dockerfile = (ROOT / "docker/research-engine/Dockerfile").read_text()
    stages = re.findall(r"^FROM .* AS (\w+)$", dockerfile, re.M)
    assert stages[-1] == "sandbox" and "worker" in stages  # no --target = the sandbox, as before
    assert "org.techi.worker-code.sha256" in dockerfile


# ---------------------------------------------------------------------- P0-02 release record
def test_release_record_is_small_atomic_and_has_the_required_fields(tmp_path: Path) -> None:
    compose = tmp_path / "compose.yaml"
    compose.write_text("services: {}\n")
    record = deploy.release_record(
        "v03.12.3-rc1",
        {"api": NEW},
        {"api": OLD},
        [compose, tmp_path / "compose.absent.yaml"],
        "2026-12-08T10:00:00Z",
    )
    path = deploy.write_release_record(tmp_path, record)
    assert path.name == "release-v03.12.3-rc1.json" and not list(tmp_path.glob("*.tmp"))
    saved = json.loads(path.read_text())
    assert saved["label"] == "v03.12.3-rc1" and saved["applied_at"] == "2026-12-08T10:00:00Z"
    assert saved["images"] == {"api": NEW} and saved["previous_images"] == {"api": OLD}
    assert (
        saved["compose_files_sha256"]["compose.yaml"]
        == hashlib.sha256(compose.read_bytes()).hexdigest()
    )
    assert saved["compose_files_sha256"]["compose.absent.yaml"] == "missing"
    deploy.write_release_record(tmp_path, record)  # a repeat replaces the record, no leftovers
    assert [p.name for p in tmp_path.glob("release-*")] == [path.name]


def test_tooling_hashes_cover_the_installed_scripts_and_skip_backups_and_caches(
    tmp_path: Path,
) -> None:
    for name, files in {
        "bin": ["techi-deploy", "techi-deploy.pre-ops2"],
        "techi_ops": ["deploy.py", "deploy.py.pre-v0391-rc1", "deploy.cpython-314.pyc"],
        "host": ["techi-external-api-firewall"],
        "runbooks": ["rollback.md"],
    }.items():
        (tmp_path / name).mkdir()
        for file in files:
            (tmp_path / name / file).write_text(f"{name}/{file}\n")
    (tmp_path / "techi_ops" / "__pycache__").mkdir()
    hashes = deploy.tooling_hashes(tmp_path)
    assert sorted(hashes) == [
        "bin/techi-deploy",
        "host/techi-external-api-firewall",
        "techi_ops/deploy.py",
    ]
    script = tmp_path / "techi_ops" / "deploy.py"
    assert hashes["techi_ops/deploy.py"] == hashlib.sha256(script.read_bytes()).hexdigest()
    assert deploy.tooling_hashes(tmp_path / "absent") == {}


def test_release_record_carries_the_tooling_hashes_and_the_current_identity_file(
    tmp_path: Path,
) -> None:
    tooling = {"techi_ops/deploy.py": "a" * 64, "bin/techi-deploy": "b" * 64}
    record = deploy.release_record(
        "v03.12.8-rc1", {"api": NEW}, {}, [], "2026-12-08T10:00:00Z", tooling
    )
    assert record["tooling_sha256"] == dict(sorted(tooling.items()))
    assert deploy.release_record("x1", {}, {}, [], "now")["tooling_sha256"] == {}
    deploy.write_release_record(tmp_path, record)
    current = deploy.write_release_record(tmp_path, record, "release.json")
    assert current.name == "release.json" and not list(tmp_path.glob("*.tmp"))
    assert json.loads(current.read_text()) == json.loads(
        (tmp_path / "release-v03.12.8-rc1.json").read_text()
    )
    assert current.stat().st_mode & 0o777 == 0o600 or os.name != "posix"


def test_env_value_reads_the_previous_api_image() -> None:
    assert deploy.env_value(f"A=1\nTECHI_API_IMAGE={OLD}\n", "TECHI_API_IMAGE") == OLD
    assert deploy.env_value("A=1\n", "TECHI_API_IMAGE") is None


# ---------------------------------------------------------------- images per typical change set (2026-12-09)
@pytest.mark.parametrize(
    ("files", "images"),
    [
        (("dashboard/src/pages/Research.tsx",), ["api"]),
        (("packages/maq-api/src/maq_api/routes/research_learning.py",), ["api"]),
        (("packages/maq-api/src/maq_api/research/campaigns.py",), ["api", "worker"]),
        (("packages/maq-markets/src/maq_markets/sessions.py",), ["api", "worker"]),
        (("packages/maq-api/src/maq_api/messages.py",), ["api", "worker"]),
        (("uv.lock",), ["api", "worker"]),
        (("research_engine/engine.py",), ["worker", "sandbox"]),
        (("docker/research-engine/Dockerfile",), ["worker", "sandbox"]),
        (("deploy/research-worker/research_worker.py",), ["worker"]),
        (("compose.research-worker.yaml",), []),
        (("docker/backup/Dockerfile",), ["backup"]),
        (("services/mt5-gateway/src/maq_mt5_gateway/app.py",), ["gateway"]),
        (
            (
                "docs/PENDING.md",
                "tests/test_release.py",
                "dashboard/src/test/pollingBudget.test.tsx",
            ),
            [],
        ),
        (("dashboard/src/api/hooks.ts", "research_engine/runner.py"), ["api", "worker", "sandbox"]),
    ],
)
def test_the_plan_builds_only_the_affected_images(
    files: tuple[str, ...], images: list[str]
) -> None:
    assert plan(*files)["images"] == images


def test_worker_recreate_and_sandbox_decision_follow_the_images() -> None:
    compose_only = plan("compose.research-worker.yaml")
    assert any("recreate the research worker" in s for s in compose_only["steps"])
    assert not any(s.startswith("build:") for s in compose_only["steps"])
    engine = plan("research_engine/engine.py")
    assert any("--image sandbox" in s and "separate decision" in s for s in engine["steps"])
    assert any("--image worker" in s for s in engine["steps"]) and engine["recreate"] == []
    lock = plan("uv.lock")
    assert any("research sandbox keeps its pinned image" in w for w in lock["warnings"])
    assert not any("worker" in s for s in plan("dashboard/src/pages/Research.tsx")["steps"])


def test_every_workspace_module_the_worker_imports_plans_a_worker_rebuild() -> None:
    """Measured, not listed by hand: import what deploy/research-worker/research_worker.py imports (module level and
    the campaign tick's lazy imports) in a clean interpreter and plan every workspace file it loaded."""
    import subprocess

    modules = ["maq_api.db.session", "maq_api.research.jobs", "maq_api.research.importer", "maq_api.factory.spec",
               "maq_api.research.campaigns", "maq_api.research.lifecycle_policy", "maq_api.services.config_versions",
               "research_engine.broker", "research_engine.runner", "research_engine.exploratory"]  # fmt: skip
    worker = (ROOT / "deploy/research-worker/research_worker.py").read_text()
    for name in (
        "maq_api.db.session",
        "maq_api.research",
        "maq_api.factory.spec",
        "research_engine",
    ):
        assert name in worker  # the list above follows the worker's own imports
    code = (
        "import importlib, json, os, sys\n"
        f"for m in {modules!r}: importlib.import_module(m)\n"
        "print(json.dumps(sorted({os.path.realpath(f) for f in (getattr(m, '__file__', None) "
        "for m in list(sys.modules.values())) if f})))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True
    )
    loaded = [os.path.relpath(f, ROOT) for f in json.loads(out.stdout)]
    workspace = [f for f in loaded if not f.startswith(("..", ".venv")) and f.endswith(".py")]
    assert any(f.startswith("packages/maq-api/src/maq_api/research/") for f in workspace)
    missing = [f for f in workspace if "worker" not in plan(f)["images"]]
    assert missing == []


# --------------------------------------------------------------------------- R-3: observe (v03.17.1)
def _observe(
    samples: list[dict[str, str]], monkeypatch: pytest.MonkeyPatch
) -> tuple[int, list[str]]:
    """Run ``deploy.observe`` over scripted ``docker inspect`` answers (one dict per sample: container -> stdout)."""
    monkeypatch.setattr(deploy.time, "sleep", lambda _s: None)
    calls: list[str] = []

    def runner(cmd: list[str]) -> Result:
        name = cmd[2]
        calls.append(name)
        sample = samples[min((len(calls) - 1) // 4, len(samples) - 1)]
        text = sample.get(name, "")
        return Result(0 if text else 1, text + ("\n" if text else ""), "")

    lines: list[str] = []
    rc = deploy.observe(argparse.Namespace(minutes=5), runner=runner, out=lines.append)
    return rc, lines


_OK = {"techi-api-1": "healthy:0", "techi-mt5-1": "healthy:2", "techi-proxy-1": "healthy:0",
       "techi-postgres-1": "healthy:0"}  # fmt: skip


def test_observe_a_static_restart_count_is_a_baseline_not_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rc, lines = _observe([_OK], monkeypatch)
    assert rc == 0 and lines[-1] == "observation: clean"
    assert "restart baseline: api=0 mt5=2 proxy=0 postgres=0" in lines


def test_observe_flags_a_restart_during_the_observation(monkeypatch: pytest.MonkeyPatch) -> None:
    rc, lines = _observe([_OK, _OK, {**_OK, "techi-mt5-1": "healthy:3"}], monkeypatch)
    assert rc == 1 and lines[-1] == "observation: 3 unhealthy sample(s)"


def test_observe_flags_unhealthy_starting_and_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """``unhealthy:0`` contains ``healthy:0``: the earlier substring check let it pass."""
    for state in ("unhealthy:0", "starting:0", ""):
        rc, _ = _observe([_OK, {**_OK, "techi-api-1": state}], monkeypatch)
        assert rc == 1, state


def test_observe_watches_the_second_terminal_where_it_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deploy.time, "sleep", lambda _s: None)

    def go(second: str) -> tuple[int, list[str]]:
        lines: list[str] = []

        def runner(cmd: list[str]) -> Result:
            text = "sha256:x" if cmd[-1] == "{{.Id}}" else second if cmd[2] == "techi-mt5-ea-1" else "healthy:0"
            return Result(0 if text else 1, text, "")

        return deploy.observe(argparse.Namespace(minutes=5), runner=runner, out=lines.append), lines

    rc, lines = go("healthy:1")
    assert rc == 0 and "restart baseline: api=0 mt5=0 proxy=0 postgres=0 mt5-ea=1" in lines
    assert go("unhealthy:1")[0] == 1


# --------------------------------------------------------------------------- OD-48: risk-based change classes (P0)
API = "packages/maq-api/src/maq_api/"


@pytest.mark.parametrize(
    ("path", "cls"),
    [
        # A: UI and presentation
        ("dashboard/src/pages/Overview.tsx", "A"),
        ("dashboard/src/components/Layout.tsx", "A"),
        ("dashboard/src/test/intradayStop.test.tsx", "A"),
        ("dashboard/package.json", "A"),
        # the CRITICAL dashboard files stay C; the API contract files are B
        ("dashboard/src/api/client.ts", "C"),
        ("dashboard/src/lib/auth.tsx", "C"),
        ("dashboard/src/lib/webauthn.ts", "C"),
        ("dashboard/src/pages/Security.tsx", "C"),
        ("dashboard/package-lock.json", "C"),
        ("dashboard/src/api/types.ts", "B"),
        ("dashboard/src/api/serverMessages.json", "B"),
        # B: research, analytics, internal API
        ("research_engine/engine.py", "B"),
        ("deploy/research-worker/research_worker.py", "B"),
        ("compose.research-worker.yaml", "B"),
        (API + "research/campaigns.py", "B"),
        (API + "research/worker_status.py", "B"),
        (API + "factory/candidates.py", "B"),
        (API + "services/ai_diagnostics.py", "B"),
        (API + "services/ai_costs.py", "B"),
        (API + "services/research_datasets.py", "B"),
        (API + "routes/research.py", "B"),
        (API + "routes/research_learning.py", "B"),
        ("packages/maq-api/tests/test_research_jobs.py", "B"),
        ("tools/ci/ci_plan.py", "B"),
        # research modules that stay C
        *((API + f"research/{m}.py", "C") for m in ("spans", "firewall", "datasets", "trial_ledger", "qualification",
                                                    "jobs", "protocols", "confirmatory_spans", "agents")),
        (API + "research/validation_protocol.py", "C"),
        (API + "factory/holdout.py", "C"),
        (API + "factory/holdout_dataset.py", "C"),
        (API + "factory/promotion.py", "C"),
        (API + "factory/promotion_decisions.py", "C"),
        (API + "factory/generator.py", "C"),
        (API + "services/ai_accounts.py", "C"),
        ("research_engine/runner.py", "C"),
        ("research_engine/broker.py", "C"),
        # C: trading, risk, execution, database, authentication, locks, gateways, migrations, anything unnamed
        ("packages/maq-core/src/maq_core/safety.py", "C"),
        ("packages/maq-risk/src/maq_risk/kernel.py", "C"),
        ("packages/maq-brokers/src/maq_brokers/mt5.py", "C"),
        ("services/mt5-gateway/src/maq_mt5_gateway/app.py", "C"),
        (API + "db/migrations/versions/0028_x.py", "C"),
        (API + "db/models.py", "C"),
        (API + "security/auth.py", "C"),
        (API + "permissions.py", "C"),
        (API + "app.py", "C"),
        (API + "services/signal_paper.py", "C"),
        (API + "services/analysis.py", "C"),
        (API + "scalping/engine.py", "C"),
        (API + "routes/factory.py", "C"),
        ("config/risk_config.yaml", "C"),
        ("deploy/techi_ops/dbroles.py", "C"),
        ("deploy/host/techi-research-launcher", "C"),
        ("compose.yaml", "C"),
        ("uv.lock", "C"),
        ("docker/api/Dockerfile", "C"),
        ("tests/test_execution_lockdown.py", "C"),
        ("tests/fakes/mt5.py", "C"),
        ("conftest.py", "C"),
        ("something/new.bin", "C"),
        # nothing deploys
        ("docs/RELEASE_STATUS.md", "-"),
        ("dev/compose.yaml", "-"),
    ],
)
def test_change_class_of_representative_paths(path: str, cls: str) -> None:
    assert delivery.risk_class_of(path) == cls


def test_a_change_set_gets_the_highest_class_and_its_checks() -> None:
    ui = plan("dashboard/src/pages/Research.tsx")
    assert ui["risk_class"] == "A" and "Playwright smoke (fast.yml)" in ui["checks"]
    assert not any("npm audit" in c for c in ui["checks"]) and "full ci.yml" not in str(ui["checks"])
    assert "operator approval of the deployment" in ui["controls"]  # mandatory controls never drop
    assert any("npm audit" in c for c in plan("dashboard/package.json")["checks"])

    research = plan("dashboard/src/pages/Research.tsx", API + "research/campaigns.py")
    assert research["risk_class"] == "B" and research["class_reasons"] == [API + "research/campaigns.py"]
    assert any("test_api_contract.py" in c for c in research["checks"])
    assert any(c.startswith("focused review:") and "campaigns.py" in c for c in research["checks"])
    assert "web build (npm run build)" in research["checks"]  # the dashboard file still gets its web checks
    assert not any(c.startswith("focused review") for c in plan(API + "research/worker_status.py")["checks"])

    critical = plan("dashboard/src/pages/Research.tsx", API + "research/campaigns.py", API + "research/spans.py")
    assert critical["risk_class"] == "C" and critical["class_reasons"] == [API + "research/spans.py"]
    for check in ("targeted tests; full ci.yml + security.yml and independent review for large or critical changes (OD-48, 2026-12-23)",
                  "verified local backup", "verified rollback", "written operator approval", "deployment window",
                  "5-minute observation"):  # fmt: skip
        assert check in critical["checks"], check
    assert any("full Python suite" in c for c in plan(API + "app.py")["checks"])


def test_classes_never_change_qa_levels_or_what_is_built() -> None:
    """The class picks the release procedure; tests, images and recreated services stay as they were."""
    p = plan(API + "research/campaigns.py")
    assert p["qa_level"] == "CRITICAL" and p["images"] == ["api", "worker"] and p["risk_class"] == "B"
    docs = plan("docs/RELEASE_STATUS.md", "packages/maq-api/tests/test_auth.py")
    assert docs["risk_class"] == "B" and docs["controls"] == [] and docs["steps"] == ["nothing to build or deploy"]
    assert "component-only deployment" not in docs["checks"]
    assert plan("docs/A.md")["risk_class"] == "-" and plan()["risk_class"] == "-"


def test_the_classes_are_documented_in_the_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        delivery.main(["--help"])
    text = capsys.readouterr().out
    for line in ("* A (UI and presentation)", "* B (research, analytics, internal API)", "* C (trading", "OD-48"):
        assert line in text, line

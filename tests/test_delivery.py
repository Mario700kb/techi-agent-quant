"""Component-aware delivery planning (tools/release/delivery.py) and the host executor (deploy/techi_ops/deploy.py)."""

from __future__ import annotations

import argparse
import importlib.util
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

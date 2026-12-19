"""The CI security gates themselves (Phase 3.2a / M1): pins, waivers and fail-closed jobs."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
import yaml

from tools.ci import check_ci_policy as policy
from tools.ci import grype_waivers as waivers

ROOT = Path(__file__).resolve().parents[1]
SECURITY = ROOT / ".github" / "workflows" / "security.yml"


def load_workflow(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


# Secrets created 10001:10001 0400 on Linux (local-docker.md §2); only UID 10001 can read them.
UID_10001_SECRETS = frozenset({"techi_db_password", "techi_kek_v1", "techi_session_key"})


class TestComposeHardening:
    """The shipped compose.yaml itself (T-CMP-01, T-SEC-C01/C02 preconditions).

    T-SEC-C02 proves on Linux that only the owning UID can read a 0400 secret; this checks that
    every service mounting such a secret actually runs as that UID (review R3-4: `backup` ran
    as the postgres image's UID 999 and could not have read its password on Linux).
    """

    @pytest.fixture
    def services(self) -> dict:
        return yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]

    def test_services_with_10001_secrets_run_as_10001(self, services: dict) -> None:
        for name, service in services.items():
            if UID_10001_SECRETS & set(service.get("secrets", [])):
                assert service.get("user") == "10001:10001", name

    def test_postgres_reads_only_its_own_password_copy(self, services: dict) -> None:
        assert services["postgres"]["secrets"] == ["techi_db_password_pg"]

    def test_every_service_drops_privileges(self, services: dict) -> None:
        for name, service in services.items():
            assert service.get("cap_drop") == ["ALL"], name
            assert "no-new-privileges:true" in service.get("security_opt", []), name
            assert not service.get("privileged"), name
            assert "docker.sock" not in str(service.get("volumes", [])), name

    def test_only_the_proxy_publishes_and_only_on_loopback(self, services: dict) -> None:
        published = {name: s["ports"] for name, s in services.items() if s.get("ports")}
        assert set(published) == {"proxy"}
        assert all(str(port).startswith("127.0.0.1:") for port in published["proxy"])

    def test_no_secret_value_in_the_environment(self, services: dict) -> None:
        for name, service in services.items():
            for key, value in (service.get("environment") or {}).items():
                if any(word in key for word in ("PASSWORD", "TOKEN", "KEK", "SESSION_KEY")):
                    assert key.endswith(("_FILE", "_SECRET")), f"{name}: {key}"
                    assert str(value).startswith("/run/secrets/"), f"{name}: {key}"


class TestRepositoryPolicy:
    def test_repository_has_no_policy_violation(self) -> None:
        assert policy.check_repository(ROOT) == []

    def test_security_workflow_has_every_gate(self) -> None:
        jobs = load_workflow(SECURITY)["jobs"]
        assert {"policy", "secrets", "python-deps", "npm-deps", "postgres", "container",
                "image-caddy", "image-mt5", "image-postgres-report", "compose-secrets",
                "compose-linux"} <= set(jobs)  # fmt: skip

    def test_image_and_compose_checks_are_independent_jobs(self) -> None:
        # R4-FIX-03: a failing scan must not skip another check. Each job needs only `policy`,
        # never another scan, and no job or step opts out of failing (no continue-on-error,
        # no always()/failure() conditions that would hide or replace a result).
        jobs = load_workflow(SECURITY)["jobs"]
        for name in ("container", "image-caddy", "image-mt5", "image-postgres-report",
                     "compose-secrets"):  # fmt: skip
            assert jobs[name].get("needs") == "policy", name
            assert "if" not in jobs[name], name
            for step in jobs[name]["steps"]:
                assert "continue-on-error" not in step and "if" not in step, (name, step)
        others = {"container", "image-caddy", "image-mt5", "image-postgres-report",
                  "compose-secrets"}  # fmt: skip
        for name, job in jobs.items():
            needs = job.get("needs", [])
            needs = [needs] if isinstance(needs, str) else needs
            assert not others & set(needs), f"{name} depends on {needs}"

    def test_each_scan_job_updates_the_grype_db_fail_closed(self) -> None:
        jobs = load_workflow(SECURITY)["jobs"]
        for name in ("container", "image-caddy", "image-mt5", "image-postgres-report"):
            update = [s for s in jobs[name]["steps"] if 'grype" db update' in s.get("run", "")]
            assert update, name
            assert update[0]["env"]["GRYPE_DB_REQUIRE_UPDATE_CHECK"] == "true", name
            assert update[0]["env"]["GRYPE_DB_VALIDATE_AGE"] == "true", name

    def test_api_image_scan_and_policy_stay_gates(self) -> None:
        steps = load_workflow(SECURITY)["jobs"]["container"]["steps"]
        runs = "\n".join(s.get("run", "") for s in steps)
        assert "tools/ci/check_image.py techi-api:ci" in runs
        assert 'grype" techi-api:ci' in runs and "--fail-on critical" in runs

    def test_postgres_report_is_report_only_and_secret_check_has_its_own_image(self) -> None:
        jobs = load_workflow(SECURITY)["jobs"]
        report = "\n".join(s.get("run", "") for s in jobs["image-postgres-report"]["steps"])
        assert "$TECHI_CI_POSTGRES_IMAGE" in report and "--fail-on" not in report
        secrets = [s.get("run", "") for s in jobs["compose-secrets"]["steps"]]
        assert "docker build -f docker/api/Dockerfile -t techi-api:ci ." in secrets
        assert secrets[-1] == "tools/ci/compose-secret-check.sh"

    def test_real_compose_rehearsal_runs_on_linux_with_a_ci_only_postgres(self) -> None:
        job = load_workflow(SECURITY)["jobs"]["compose-linux"]
        assert job["runs-on"] == "ubuntu-latest"
        assert job["env"]["TECHI_POSTGRES_IMAGE"].startswith("postgres:18.6-bookworm@sha256:")
        assert any(step.get("run") == "tools/ci/compose-rehearsal.sh" for step in job["steps"])
        script = (ROOT / "tools/ci/compose-rehearsal.sh").read_text(encoding="utf-8")
        for needle in ('uname -s)" != "Linux"', "audit verify-config --anchor", "restore",
                       "anchor missed the truncation", "TRUNCATE config_audit_events"):  # fmt: skip
            assert needle in script, needle

    def test_proxy_image_is_scanned(self) -> None:
        steps = load_workflow(SECURITY)["jobs"]["image-caddy"]["steps"]
        caddy = [s for s in steps if "Caddy" in s.get("name", "")]
        assert caddy and "--fail-on critical" in caddy[0]["run"]
        assert "caddy:[^ ]+@sha256:" in caddy[0]["run"]  # the digest pinned in compose.yaml
        # G-7 / D-59: the gate scans the image that runs (the derived edge image), not the base
        assert "docker build -f docker/edge/Dockerfile" in caddy[0]["run"]
        assert 'grype" techi-edge:ci' in caddy[0]["run"]

    def test_edge_image_is_the_official_pin_plus_only_the_zlib_fix(self) -> None:
        # G-7 / D-59: no default base (fails closed), exact zlib version, nothing else changed.
        text = (ROOT / "docker/edge/Dockerfile").read_text(encoding="utf-8")
        code = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        assert code[:2] == ["ARG CADDY_IMAGE", "FROM ${CADDY_IMAGE}"]
        assert "ARG ZLIB_VERSION=1.4-r0" in code
        assert sum(ln.startswith("RUN ") for ln in code) == 1
        assert 'apk add --no-cache --upgrade "zlib=${ZLIB_VERSION}"' in text
        assert not any(ln.startswith(("USER", "ENTRYPOINT", "CMD", "COPY", "ADD")) for ln in code)
        proxy = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"][
            "proxy"]  # fmt: skip
        assert proxy["image"] == "techi-edge:local"
        assert proxy["build"]["dockerfile"] == "docker/edge/Dockerfile"
        assert re.fullmatch(r"caddy:[0-9][^@]*@sha256:[0-9a-f]{64}",
                            proxy["build"]["args"]["CADDY_IMAGE"])  # fmt: skip
        assert proxy["user"] == "10002:10002" and proxy["read_only"] is True

    def test_api_image_takes_only_exact_debian_fixes_from_a_dated_archive(self) -> None:
        # AQ #18: reproducible (dated, signed archive and exact versions), only upgrades, before Perl is removed.
        text = (ROOT / "docker/api/Dockerfile").read_text(encoding="utf-8")
        step = text[text.index("ARG DEBIAN_SECURITY_SNAPSHOT") : text.index("RUN dpkg --purge")]
        assert re.search(r"^ARG DEBIAN_SECURITY_SNAPSHOT=20\d{6}T\d{6}Z$", step, re.M)
        assert "snapshot.debian.org/archive/debian-security/${DEBIAN_SECURITY_SNAPSHOT}" in step
        install = step[step.index("install -y") : step.index("&& rm -rf")]
        options = [w for w in step.split() if w.startswith(("-y", "--", "-o", "Acquire", "APT", "[")) or "=yes" in w or "=no]" in w]
        assert options == ["[check-valid-until=no]", "-o", "Acquire::Retries=3", "-o", "Acquire::Retries=3",
                           "-y", "--only-upgrade", "--no-install-recommends"]  # nothing that skips a signature or goes back  # fmt: skip
        packages = [w for w in install.split() if w[0].isalpha() and w != "install"]
        assert packages and all(re.fullmatch(r"[a-z0-9.+-]+=[0-9][^=\s]*", w) for w in packages), packages
        assert text.count("apt-get") == step.count("apt-get")

    def test_mt5_image_is_built_and_gated(self) -> None:
        jobs = load_workflow(SECURITY)["jobs"]
        runs = "\n".join(s.get("run", "") for s in jobs["image-mt5"]["steps"])
        assert "docker build -f docker/mt5/Dockerfile" in runs
        assert 'grype" techi-mt5:ci' in runs and "--fail-on critical" in runs
        policy_runs = "\n".join(s.get("run", "") for s in jobs["policy"]["steps"])
        assert "tools/release/mt5_requirements.py --check" in policy_runs

    def test_binaries_are_sha256_pinned(self) -> None:
        env = load_workflow(SECURITY)["env"]
        for tool in ("GITLEAKS", "GRYPE"):
            assert env[f"{tool}_URL"].startswith("https://github.com/")
            assert len(env[f"{tool}_SHA256"]) == 64
        assert "v8.30.1" in env["GITLEAKS_URL"]
        assert "v0.121.2" in env["GRYPE_URL"]  # M0-D3

    def test_grype_db_update_fails_closed(self) -> None:
        text = SECURITY.read_text(encoding="utf-8")
        assert 'GRYPE_DB_REQUIRE_UPDATE_CHECK: "true"' in text
        assert "--fail-on critical" in text

    def test_postgres_is_18_6_only_in_ci_and_digest_pinned(self) -> None:
        service = load_workflow(SECURITY)["jobs"]["postgres"]["services"]["postgres"]
        assert service["image"].startswith("postgres:18.6-bookworm@sha256:f1ea2a1a")

    def test_api_python_base_is_the_approved_trixie_digest(self) -> None:
        # B-OP-1 (D-49): slim-bookworm carries Critical won't-fix CVEs (glibc, SQLite); the
        # operator approved python:3.13-slim-trixie pinned by index digest. Build and runtime
        # stages share the ARG, so the venv is built against the same glibc it runs on.
        # v03.4.7: Debian 13.8 index 7249d558 (pushed 2026-11-24) under the operator's one-time
        # exception to the 7-day rule of 2026-11-25 (BASE_IMAGE_POLICY_EXCEPTION_2026-11-25).
        text = (ROOT / "docker" / "api" / "Dockerfile").read_text(encoding="utf-8")
        assert ("ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:"
                "7249d5587b78209a006dc4a3b5340678f84ea729239193aa559962cd8c1fce50\n") in text  # fmt: skip
        assert "slim-bookworm@" not in text
        # build, runtime and the local dev stage (dev/techi-dev): all on the same pinned base
        assert text.count("FROM ${PYTHON_IMAGE} AS ") == 3
        assert "FROM ${PYTHON_IMAGE} AS dev\n" in text and text.rstrip().endswith('"--behind-proxy"]')

    def test_pip_audit_is_isolated_and_hash_pinned(self) -> None:
        reqs = (ROOT / "tools" / "ci" / "pip-audit" / "requirements.txt").read_text()
        assert "pip-audit==2.10.1" in reqs
        assert "--hash=sha256:" in reqs
        lock = (ROOT / "uv.lock").read_text()
        assert 'name = "pip-audit"' not in lock  # M0-D2: never in the application graph
        steps = load_workflow(SECURITY)["jobs"]["python-deps"]["steps"]
        commands = " ".join(str(s.get("run", "")) for s in steps)
        assert "--require-hashes" in commands and "--disable-pip" in commands
        assert "--strict" in commands

    def test_ruff_security_rules_are_enabled(self) -> None:
        text = (ROOT / "pyproject.toml").read_text()
        assert '"S",   # flake8-bandit' in text


class TestPolicyChecker:
    def write(self, tmp_path: Path, text: str) -> Path:
        path = tmp_path / "wf.yml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_tag_pinned_action_is_rejected(self, tmp_path: Path) -> None:
        wf = self.write(tmp_path, "on: push\npermissions: {}\njobs:\n  a:\n    steps:\n"
                        "      - uses: actions/setup-node@v4\n")  # fmt: skip
        assert any("full commit SHA" in e for e in policy.check_workflow(wf))

    def test_checkout_must_not_persist_credentials(self, tmp_path: Path) -> None:
        wf = self.write(tmp_path, "on: push\npermissions: {}\njobs:\n  a:\n    steps:\n"
                        f"      - uses: actions/checkout@{'a' * 40}\n")  # fmt: skip
        assert any("persist-credentials" in e for e in policy.check_workflow(wf))

    @pytest.mark.parametrize(
        ("snippet", "message"),
        [
            ("    continue-on-error: true\n", "advisory"),
            ("    services:\n      db:\n        image: postgres:18\n", "digest"),
            ("    steps:\n      - run: curl -sSL https://x/install.sh | sh\n", "shell"),
            ("    steps:\n      - run: trivy image x\n", "Trivy"),
        ],
    )
    def test_violations_are_reported(self, tmp_path: Path, snippet: str, message: str) -> None:
        wf = self.write(tmp_path, "on: push\npermissions: {}\njobs:\n  a:\n" + snippet)
        assert any(message in e for e in policy.check_workflow(wf))

    def test_missing_permissions_and_prt_are_rejected(self, tmp_path: Path) -> None:
        wf = self.write(tmp_path, "on:\n  pull_request_target:\njobs: {}\n")
        errors = policy.check_workflow(wf)
        assert any("pull_request_target" in e for e in errors)
        assert any("permissions" in e for e in errors)

    def test_dockerfile_from_must_be_digest_pinned(self, tmp_path: Path) -> None:
        good = "a" * 64
        path = tmp_path / "Dockerfile"
        path.write_text(f"FROM python:3.13-slim@sha256:{good} AS base\nFROM base\n"
                        "FROM node:24-slim AS web\n")  # fmt: skip
        errors = policy.check_dockerfile(path)
        assert errors == [f"{path.as_posix()}: FROM node:24-slim is not pinned by digest"]

    def test_dockerfile_arg_images(self, tmp_path: Path) -> None:
        good = "a" * 64
        path = tmp_path / "Dockerfile"
        path.write_text(f"ARG BASE=python:3.13@sha256:{good}\nARG GATED\nARG BAD=node:24\n"
                        "FROM ${BASE} AS one\nFROM ${GATED}\nFROM ${BAD}\nFROM ${UNDECLARED}\n")  # fmt: skip
        errors = policy.check_dockerfile(path)
        assert len(errors) == 2
        assert any("node:24" in e for e in errors) and any("undeclared" in e for e in errors)

    def test_locally_built_images_are_exempt_only_when_built_here(self, tmp_path: Path) -> None:
        path = tmp_path / "compose.yaml"
        path.write_text(yaml.safe_dump({"services": {
            "builder": {"image": "techi-api:local", "build": "."},
            "user": {"image": "techi-api:local"},
            "other": {"image": "techi-other:local"},
        }}))  # fmt: skip
        errors = policy.check_compose(path)
        assert len(errors) == 1 and "service other" in errors[0]

    def test_compose_image_digest_or_required_variable(self, tmp_path: Path) -> None:
        path = tmp_path / "compose.yaml"
        path.write_text(yaml.safe_dump({"services": {
            "ok": {"image": "x@sha256:" + "b" * 64},
            "gated": {"image": "${TECHI_PG_IMAGE:?set the verified digest}"},
            "bad": {"image": "postgres:18", "privileged": True},
            "built": {"build": "."},
        }}))  # fmt: skip
        errors = policy.check_compose(path)
        assert len(errors) == 2 and all("service bad" in e for e in errors)


class TestWaivers:
    TODAY = date(2026, 11, 15)

    def entry(self, **overrides: object) -> dict:
        base = {"vulnerability": "CVE-2026-12345", "package": "openssl", "reason": "n/a",
                "owner": "operator", "approved": "2026-11-01", "expires": "2027-01-15"}  # fmt: skip
        return {**base, **overrides}

    def test_shipped_file_is_valid_and_empty(self) -> None:
        data = yaml.safe_load((ROOT / "security" / "grype-waivers.yaml").read_text())
        assert waivers.validate(data, self.TODAY) == []

    def test_valid_waiver_becomes_an_ignore_rule(self) -> None:
        rules = waivers.validate({"waivers": [self.entry()]}, self.TODAY)
        assert rules == [{"vulnerability": "CVE-2026-12345", "package": {"name": "openssl"}}]
        assert waivers.grype_config(rules)["fail-on-severity"] == "critical"

    @pytest.mark.parametrize(
        ("overrides", "message"),
        [
            ({"owner": ""}, "missing owner"),
            ({"expires": "2026-11-14"}, "expired"),
            ({"expires": "2027-03-01"}, "90 days"),
            ({"vulnerability": "SNYK-1"}, "not a CVE"),
            ({"extra": "x"}, "unknown field"),
            ({"expires": "2026-10-01"}, "before it was approved"),
        ],
    )
    def test_invalid_waivers_fail_closed(self, overrides: dict, message: str) -> None:
        with pytest.raises(waivers.WaiverError, match=message):
            waivers.validate({"waivers": [self.entry(**overrides)]}, self.TODAY)

    def test_cli_exit_code(self, tmp_path: Path) -> None:
        bad = tmp_path / "w.yaml"
        bad.write_text(yaml.safe_dump({"waivers": [self.entry(expires="2026-01-01")]}))
        out = tmp_path / "grype.yaml"
        assert waivers.main([str(bad), "--out", str(out), "--today", "2026-11-15"]) == 1
        assert not out.exists()
        good = tmp_path / "g.yaml"
        good.write_text("waivers: []\n")
        assert waivers.main([str(good), "--out", str(out), "--today", "2026-11-15"]) == 0
        assert yaml.safe_load(out.read_text())["ignore"] == []


def test_installer_refuses_bad_input(tmp_path: Path) -> None:
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not available")
    script = ROOT / "tools" / "ci" / "install-verified-binary.sh"
    cases = [
        ("https://example.com/x.tar.gz", "a" * 64, "x"),
        ("https://github.com/o/r/releases/download/v1/x.tar.gz", "short", "x"),
        ("https://github.com/o/r/releases/download/v1/x.tar.gz", "a" * 64, "../x"),
    ]
    for url, digest, name in cases:
        result = subprocess.run([bash, str(script), url, digest, name, str(tmp_path)],
                                capture_output=True, text=True, check=False)  # fmt: skip
        assert result.returncode != 0
        assert not any(tmp_path.iterdir())


class TestImagePinsHaveOneSource:
    """R5-G G1/G2: a digest bump must reach every file at once. The CI Caddy gate scans the
    digest in compose.yaml only, so the edge emulator (tests/edge) must use the same one; the
    PostgreSQL pin (B-OP-2) touches several workflow lines that must stay identical."""

    PIN = re.compile(r"\b(caddy|postgres):([0-9][^\s\"'@]*)@sha256:([0-9a-f]{64})")
    FILES = ("compose.yaml", "compose.linode.yaml", "tests/edge/*.yaml", ".github/workflows/*.yml",
             "deploy/**/*", "tools/ci/*.sh", "docker/**/Dockerfile")  # fmt: skip

    def pins(self) -> dict[str, list[tuple[str, str, str]]]:
        found: dict[str, list[tuple[str, str, str]]] = {}
        for pattern in self.FILES:
            for path in sorted(ROOT.glob(pattern)):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                rel = path.relative_to(ROOT).as_posix()
                for image, tag, digest in self.PIN.findall(text):
                    found.setdefault(image, []).append((rel, tag, digest))
        return found

    def test_caddy_has_exactly_one_pin_everywhere(self) -> None:
        caddy = self.pins()["caddy"]
        assert {"compose.yaml", "tests/edge/compose.edge-test.yaml"} <= {f for f, _, _ in caddy}
        assert len({(tag, digest) for _, tag, digest in caddy}) == 1, caddy

    def test_each_postgres_tag_has_one_digest(self) -> None:
        by_tag: dict[str, set[str]] = {}
        for _, tag, digest in self.pins().get("postgres", []):
            by_tag.setdefault(tag, set()).add(digest)
        assert by_tag and all(len(d) == 1 for d in by_tag.values()), by_tag

    def test_ci_only_postgres_never_reaches_the_deployment_files(self) -> None:
        for path, tag, _ in self.pins().get("postgres", []):
            if tag.startswith("18.6"):
                assert path.startswith((".github/workflows/", "tools/ci/")), path

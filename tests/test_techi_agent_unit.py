"""P0-03: the techi-agent unit templates and the rotation runbook hold placeholders only (never a token)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIT_DIR = ROOT / "deploy" / "host" / "techi-agent"
RUNBOOK = ROOT / "deploy" / "runbooks" / "techi-agent-hardening.md"
UNIT = UNIT_DIR / "techi-agent.service"
ENROLL = UNIT_DIR / "techi-agent-enroll.service"
PHASE2 = UNIT_DIR / "techi-agent.hardening-phase2.conf"
PLACEHOLDER = re.compile(r"<[A-Z][A-Z_]+>")


def active_lines(path: Path) -> list[str]:
    return [x.strip() for x in path.read_text().splitlines() if x.strip() and not x.startswith("#")]


def test_the_templates_exist_and_the_unit_carries_no_secret_option_or_value() -> None:
    for path in (UNIT, ENROLL, PHASE2, RUNBOOK):
        assert path.is_file(), path.name
    text = "\n".join(active_lines(UNIT) + active_lines(PHASE2))
    assert not re.search(r"token|secret|password|key", text, re.I)
    assert "EnvironmentFile" not in text  # the normal unit needs no secret at run time


def test_the_unit_is_hardened_without_breaking_self_update() -> None:
    lines = active_lines(UNIT)
    for required in ("NoNewPrivileges=yes", "ProtectSystem=full", "UMask=0077", "Restart=always"):
        assert required in lines, required
    writable = next(x for x in lines if x.startswith("ReadWritePaths="))
    # the agent replaces its own binary: its directory and its state must stay writable under ProtectSystem
    assert "<AGENT_BINARY_DIR>" in writable and "<AGENT_STATE_DIR>" in writable
    assert not any(x.startswith("User=root") for x in lines)


def test_the_phase_two_dropin_is_stricter_and_keeps_the_identity_lines_opt_in() -> None:
    text = PHASE2.read_text()
    assert "ProtectSystem=strict" in active_lines(PHASE2)
    assert "#User=<AGENT_USER>" in text and "#CapabilityBoundingSet=<CAPABILITY_LIST>" in text
    assert not any(x.startswith(("User=", "CapabilityBoundingSet=")) for x in active_lines(PHASE2))


def test_the_enrolment_unit_reads_the_token_from_a_credential_only() -> None:
    lines = active_lines(ENROLL)
    assert "Type=oneshot" in lines
    assert "LoadCredential=enrollment-token:<ENROLLMENT_CREDENTIAL_FILE>" in lines
    [start] = [x for x in lines if x.startswith("ExecStart=")]
    known = '"$$(cat "$$CREDENTIALS_DIRECTORY/enrollment-token")"'
    assert known in start
    literal = start.replace(known, "").replace("-enrollment-token", "")
    assert not re.search(r"[A-Za-z0-9+/_-]{24,}", literal)  # no long literal value


def test_every_placeholder_is_documented_in_the_runbook_and_no_address_is_committed() -> None:
    runbook = RUNBOOK.read_text()
    for path in (UNIT, ENROLL, PHASE2):
        for name in set(PLACEHOLDER.findall(path.read_text())):
            assert name in runbook, (path.name, name)
    for path in (UNIT, ENROLL, PHASE2, RUNBOOK):
        assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", path.read_text()), path.name


def test_the_runbook_never_asks_to_print_the_unit_and_names_the_required_sections() -> None:
    text = RUNBOOK.read_text()
    assert "never `systemctl cat`" in text
    for section in (
        "Rollback",
        "Re-enrolment",
        "Risk acceptance text for OD-04",
        "systemd-analyze security",
    ):
        assert section in text, section
    assert "BROKER_WRITES_LOCKED" in text and "approval" in text.lower()

"""F18 (independent audit 2026-12-13): the shipped Grype waiver file is checked against TODAY, not only against the
fixed date of ``test_ci_security.TestWaivers``: a reviewed waiver that has expired (or lacks a reason, owner or
expiry) fails the suite on the day it lapses, not only at the next release scan. No waiver is added or removed here;
see tasks/master-remediation-sf22/evidence/F18_WAIVER_REGISTER.md."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import yaml

from tools.ci import grype_waivers

ROOT = Path(__file__).resolve().parents[1]
WAIVERS = ROOT / "security" / "grype-waivers.yaml"


def test_every_shipped_waiver_is_valid_today() -> None:
    data = yaml.safe_load(WAIVERS.read_text())
    today = datetime.now(UTC).date()
    # raises on a missing field, an expiry in the past or a lifetime above 90 days
    rules = grype_waivers.validate(data, today)
    assert len(rules) == len(data["waivers"])
    for entry in data["waivers"]:
        assert str(entry["reason"]).strip() and str(entry["owner"]).strip()
        assert grype_waivers._as_date(entry["expires"], "expires", 0) >= today


def test_the_gate_stays_critical_and_waivers_stay_narrow() -> None:
    # the waiver mechanism may only remove named (vulnerability, package) pairs; never a severity or a wildcard
    config = grype_waivers.grype_config([])
    assert config == {"fail-on-severity": "critical", "ignore": []}
    for entry in yaml.safe_load(WAIVERS.read_text())["waivers"]:
        assert grype_waivers.VULN_ID.match(str(entry["vulnerability"]))
        assert "*" not in str(entry["package"])

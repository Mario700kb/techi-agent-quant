"""Validate the reviewed Grype waivers and write a Grype config that ignores only those.

    python tools/ci/grype_waivers.py security/grype-waivers.yaml --out grype.yaml [--today D]

Fails closed (exit 1) when the waiver file is malformed, a field is missing, a waiver has
expired, or its lifetime exceeds 90 days (ADR-0015 §16). The generated config also sets the
failure threshold, so a scan with this config fails on any unwaived critical finding.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

MAX_LIFETIME = timedelta(days=90)
REQUIRED = ("vulnerability", "package", "reason", "owner", "approved", "expires")
VULN_ID = re.compile(r"^(CVE-\d{4}-\d{4,}|GHSA(-[0-9a-z]{4}){3})$")


class WaiverError(ValueError):
    pass


def _as_date(value: Any, field: str, index: int) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as error:
        raise WaiverError(f"waiver {index}: `{field}` is not an ISO date") from error


def validate(data: Any, today: date) -> list[dict[str, Any]]:
    if not isinstance(data, dict) or set(data) != {"waivers"}:
        raise WaiverError("the file must contain exactly one key: `waivers`")
    waivers = data["waivers"]
    if not isinstance(waivers, list):
        raise WaiverError("`waivers` must be a list")
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for index, entry in enumerate(waivers):
        if not isinstance(entry, dict):
            raise WaiverError(f"waiver {index}: not a mapping")
        missing = [f for f in REQUIRED if not str(entry.get(f) or "").strip()]
        if missing:
            raise WaiverError(f"waiver {index}: missing {', '.join(missing)}")
        unknown = set(entry) - set(REQUIRED)
        if unknown:
            raise WaiverError(f"waiver {index}: unknown field(s) {sorted(unknown)}")
        vuln = str(entry["vulnerability"]).strip()
        if not VULN_ID.match(vuln):
            raise WaiverError(f"waiver {index}: `{vuln}` is not a CVE or GHSA identifier")
        approved = _as_date(entry["approved"], "approved", index)
        expires = _as_date(entry["expires"], "expires", index)
        if expires < approved:
            raise WaiverError(f"waiver {index}: expires before it was approved")
        if expires - approved > MAX_LIFETIME:
            raise WaiverError(f"waiver {index}: lifetime exceeds 90 days")
        if expires < today:
            raise WaiverError(f"waiver {index} ({vuln}) expired on {expires.isoformat()}")
        key = (vuln, str(entry["package"]).strip())
        if key in seen:
            raise WaiverError(f"waiver {index}: duplicate {key}")
        seen.add(key)
        out.append({"vulnerability": vuln, "package": {"name": key[1]}})
    return out


def grype_config(ignores: list[dict[str, Any]]) -> dict[str, Any]:
    return {"fail-on-severity": "critical", "ignore": ignores}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("waivers", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--today", type=date.fromisoformat, default=date.today())
    args = parser.parse_args(argv)
    try:
        data = yaml.safe_load(args.waivers.read_text(encoding="utf-8"))
        ignores = validate(data, args.today)
    except (OSError, yaml.YAMLError, WaiverError) as error:
        print(f"grype waivers rejected: {error}", file=sys.stderr)
        return 1
    args.out.write_text(yaml.safe_dump(grype_config(ignores), sort_keys=False), encoding="utf-8")
    print(f"{len(ignores)} reviewed waiver(s); fail-on-severity: critical")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

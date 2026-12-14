"""MCI (2026-12-14): host commands of the least-privilege service identities and the research administration they
authorize (``services.service_identities``). Never a web route; the token is read from a FILE (never argv or env).

    maq-api service-identity create --name NAME --permission P [--permission P ...] --purpose TEXT [--token-out FILE] [--execute]
    maq-api service-identity list
    maq-api service-identity disable --name NAME --reason TEXT [--execute]
    maq-api research-admin factor-study --token-file F (--create BODY.json | --start KEY | --cancel KEY) [--execute]
    maq-api research-admin ledger-snapshot --token-file F --release REL [--execute]

Dry run unless ``--execute``: a dry run rolls the transaction back.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def register(sub: Any) -> None:
    sid = sub.add_parser("service-identity", help="MCI least-privilege service identities (host only)")
    sid.add_argument("action", choices=["create", "list", "disable"])
    sid.add_argument("--name")
    sid.add_argument("--permission", action="append", default=[])
    sid.add_argument("--purpose", default="")
    sid.add_argument("--reason", default="")
    sid.add_argument("--token-out", type=Path, help="create: write the token to this NEW file (0600)")
    sid.add_argument("--execute", action="store_true")
    adm = sub.add_parser("research-admin", help="MCI research administration as a service identity (host only)")
    adm.add_argument("action", choices=["factor-study", "ledger-snapshot"])
    adm.add_argument("--token-file", type=Path, required=True)
    adm.add_argument("--create", type=Path, help="factor-study: a JSON body {name, spans}")
    adm.add_argument("--start")
    adm.add_argument("--cancel")
    adm.add_argument("--release", default="")
    adm.add_argument("--execute", action="store_true")


def _token(path: Path) -> str:
    if not path.is_file() or (path.stat().st_mode & 0o077):
        raise SystemExit("maq-api research-admin: the token file must exist and be private (mode 0600)")
    return path.read_text().strip()


def run(args: argparse.Namespace, database_url: str) -> int:
    from maq_api.db.session import Database
    from maq_api.services import config_versions as cv
    from maq_api.services import service_identities as si

    database = Database(database_url)
    out: dict[str, Any]
    try:
        with database.session() as db:
            try:
                if args.command == "service-identity":
                    out = _identity(db, args, si)
                else:
                    out = _admin(db, args, si)
            except cv.VersionError as error:
                db.rollback()
                print(json.dumps(error.body()), file=sys.stderr)
                return 3
            if args.execute:
                db.commit()
            else:
                db.rollback()
                out["dry_run"] = True
    finally:
        database.dispose()
    print(json.dumps(out, indent=2, default=str))
    return 0


def _identity(db: Any, args: argparse.Namespace, si: Any) -> dict[str, Any]:
    if args.action == "list":
        return {"identities": si.listing(db)}
    if not args.name:
        raise SystemExit("--name is required")
    if args.action == "disable":
        return {"disabled": si.disable(db, args.name, reason=args.reason or "operator request", via="host_cli")["name"]}
    token = si.create(db, args.name, list(args.permission), purpose=args.purpose, created_via="host_cli")
    result: dict[str, Any] = {"created": args.name, "permissions": sorted(set(args.permission))}
    if args.execute:
        if args.token_out is None:
            raise SystemExit("--token-out FILE is required with --execute (the token is never printed)")
        fd = os.open(args.token_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(token + "\n")
        result["token_file"] = str(args.token_out)
    return result


def _admin(db: Any, args: argparse.Namespace, si: Any) -> dict[str, Any]:
    identity = si.authenticate(db, _token(args.token_file))
    if args.action == "ledger-snapshot":
        si.authorize(db, identity, "research.ledger.snapshot")
        from maq_api.research import confirmatory, ledger_floor, trial_ledger
        from maq_api.routes import research_learning as rl
        from maq_api.services import research_experiments as exps

        reads = rl._Reads(db)
        ledger = trial_ledger.accounting(db, rl._all_returns(db, reads), exps.reruns(db), exps.stress_scenarios(db),
                                         exps.reevaluations(db))  # fmt: skip
        snap = ledger_floor.snapshot(ledger, n_conf=confirmatory.ledger(db)["n_conf"], release=args.release,
                                     at=datetime.now(UTC).isoformat())  # fmt: skip
        return {"snapshot": snap, "service_identity": identity["name"],
                "next": "append this line to docs/evidence/ledger/LEDGER_SNAPSHOTS.jsonl in a reviewed commit"}
    from maq_api.research import factor_studies as fs

    if args.create is not None:
        si.authorize(db, identity, "research.factor_study.create")
        body = json.loads(args.create.read_text())
        made = fs.create(db, None, body, service=identity["name"])
        return {"created": made["key"], "looks": made["looks"], "service_identity": identity["name"]}
    for action, key in (("start", args.start), ("cancel", args.cancel)):
        if key:
            si.authorize(db, identity, f"research.factor_study.{action}", target=key)
            done = fs.act(db, None, key, action, service=identity["name"])
            return {"key": key, "status": done["status"], "service_identity": identity["name"]}
    raise SystemExit("factor-study: one of --create, --start, --cancel")

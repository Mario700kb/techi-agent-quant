"""``maq-api admin …``: host-only operator administration (ADR-0015 §1-2, D-04, D-44).

    admin create --username NAME        password prompted twice; refused while the credential
                                        store is unavailable (the admin could never enrol TOTP)
    admin reset-mfa --username NAME     removes TOTP + recovery codes, revokes every session,
                                        opens a new 24 h enrolment window; audited CRITICAL
    admin reset-password --username NAME  prompted; revokes every session; audited CRITICAL
    admin list

There is no web route, flag or variable that disables or bypasses TOTP (CLOUD_SECURITY §2.10).
"""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Callable

from sqlalchemy import select

from maq_api.db.models import Operator
from maq_api.security.auth import AuthError, AuthService
from maq_api.settings import ApiSettings

Prompt = Callable[[str], str]


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    admin = sub.add_parser("admin", help="operator accounts (host only)")
    actions = admin.add_subparsers(dest="action", required=True)
    for name in ("create", "reset-mfa", "reset-password"):
        action = actions.add_parser(name)
        action.add_argument("--username", required=True)
    actions.add_parser("list")


def run(args: argparse.Namespace, settings: ApiSettings, *, prompt: Prompt = getpass.getpass,
        out: Callable[[str], None] = print) -> int:  # fmt: skip
    from maq_api.db.session import Database

    database = Database(settings.database_url)
    service = AuthService(kek_file=settings.kek_file, session_key=None)
    try:
        if database.current_revision() != database.head_revision():
            print("maq-api admin: refused: the database is not at the head revision "
                  "(run `maq-api db upgrade`)", file=sys.stderr)  # fmt: skip
            return 2
        with database.session() as db:
            if args.action == "list":
                for op in db.scalars(select(Operator).order_by(Operator.created_at)):
                    state = "disabled" if op.disabled_at else ("enrolled" if op.totp_enabled_at
                                                               else "enrolment pending")  # fmt: skip
                    out(f"{op.username}\t{op.role}\t{state}")
                return 0
            if args.action == "create":
                password = _new_password(prompt)
                op = service.create_admin(db, args.username, password)
                out(f"created admin {op.username}. Sign in from this host (loopback) or the admin "
                    "network within 24 h and enrol TOTP; until then only enrolment is possible.")  # fmt: skip
            elif args.action == "reset-mfa":
                op = service.reset_mfa(db, args.username)
                out(f"TOTP and recovery codes of {op.username} removed; every session revoked. "
                    "Re-enrol within 24 h.")  # fmt: skip
            else:
                op = service.reset_password(db, args.username, _new_password(prompt))
                out(f"password of {op.username} changed; every session revoked.")
        return 0
    except AuthError as error:
        print(f"maq-api admin {args.action}: refused: {error.code} "
              f"({service.store_reason or 'see the runbook'})", file=sys.stderr)  # fmt: skip
        return 2
    except ValueError as error:
        print(f"maq-api admin {args.action}: refused: {error}", file=sys.stderr)
        return 2
    finally:
        service.close()
        database.dispose()


def _new_password(prompt: Prompt) -> str:
    password = prompt("New password (>= 12 characters): ")
    if prompt("Repeat the password: ") != password:
        raise ValueError("the passwords differ")
    return password

"""``maq-api admin …``: host-only operator administration (ADR-0015 §1-2, D-04, D-44).

    admin create --username NAME        password prompted twice; refused while the credential
                                        store is unavailable (the admin could never enrol TOTP)
    admin reset-mfa --username NAME     removes TOTP + recovery codes, revokes every session,
                                        opens a new 24 h enrolment window; audited CRITICAL
    admin reset-password --username NAME  prompted; revokes every session; audited CRITICAL
    admin unlock --username NAME        ends a running sign-in lockout (no password, factor or
                                        session changes); audited
    admin revoke-passkeys --username NAME  revokes every passkey (lost or compromised device;
                                        OD-36 A); audited CRITICAL. reset-mfa also revokes them
    admin list
    admin enrol-totp --username NAME    host-side TOTP enrolment (R5-D P1-3). PREPARED, NOT
                                        ACTIVATED: refuses (exit 3) while
                                        HOST_TOTP_ENROLMENT_ACTIVATED is False (ADR-0015
                                        amendment pending). Interactive terminal only.

There is no web route, flag or variable that disables or bypasses TOTP (CLOUD_SECURITY §2.10).
Host enrolment does not weaken it: password (with lockout), a fresh TOTP code claimed once,
recovery codes, every session revoked. It needs no client address at all, so a forwarded
header can never make an internet request count as the admin network.
"""

from __future__ import annotations

import argparse
import getpass
import sys
import time
from collections.abc import Callable
from typing import Final, TypeVar

from sqlalchemy import select

from maq_api.db.models import Operator
from maq_api.security.auth import AuthError, AuthService
from maq_api.settings import ApiSettings

Prompt = Callable[[str], str]
T = TypeVar("T")

# A code constant, not configuration (like BROKER_WRITES_LOCKED): turning host enrolment on
# needs the ADR-0015 amendment to be accepted and a reviewed change to this line.
HOST_TOTP_ENROLMENT_ACTIVATED: Final = False
EXIT_BLOCKED = 3


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    admin = sub.add_parser("admin", help="operator accounts (host only)")
    actions = admin.add_subparsers(dest="action", required=True)
    for name in (
        "create",
        "reset-mfa",
        "reset-password",
        "enrol-totp",
        "unlock",
        "revoke-passkeys",
    ):
        action = actions.add_parser(name)
        action.add_argument("--username", required=True)
    actions.add_parser("list")


def run(args: argparse.Namespace, settings: ApiSettings, *, prompt: Prompt = getpass.getpass,
        out: Callable[[str], None] = print,
        isatty: Callable[[], bool] = lambda: sys.stdin.isatty()) -> int:  # fmt: skip
    from maq_api.db.session import Database

    if args.action == "enrol-totp":
        if not HOST_TOTP_ENROLMENT_ACTIVATED:
            print("maq-api admin enrol-totp: BLOCKED: host TOTP enrolment is prepared but not "
                  "activated (ADR-0015 amendment pending; R5-D P1-3)", file=sys.stderr)  # fmt: skip
            return EXIT_BLOCKED
        if not isatty():
            print("maq-api admin enrol-totp: refused: run it in an interactive terminal on the "
                  "host (explicit local authorization)", file=sys.stderr)  # fmt: skip
            return 2

    database = Database(settings.database_url)
    service = AuthService(kek_file=settings.kek_file, session_key=None)
    try:
        if database.current_revision() != database.head_revision():
            print("maq-api admin: refused: the database is not at the head revision "
                  "(run `maq-api db upgrade`)", file=sys.stderr)  # fmt: skip
            return 2
        if args.action == "enrol-totp":  # its own short transactions, none open while prompting
            return _enrol_totp(args, service, database, prompt, out)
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
            elif args.action == "reset-password":
                op = service.reset_password(db, args.username, _new_password(prompt))
                out(f"password of {op.username} changed; every session revoked.")
            elif args.action == "unlock":
                op = service.unlock(db, args.username)
                out(f"sign-in lockout of {op.username} cleared; nothing else changed.")
            elif args.action == "revoke-passkeys":
                count = service.revoke_passkeys_host(db, args.username)
                out(f"{count} passkey(s) of {args.username} revoked; password + TOTP still works.")
        return 0
    except AuthError as error:
        if error.delay:
            time.sleep(error.delay)  # the global failure delay (A-4), after the commit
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


def _enrol_totp(args: argparse.Namespace, service: AuthService, database: object,
                prompt: Prompt, out: Callable[[str], None]) -> int:  # fmt: skip
    """Two transactions: the pending secret is committed before the code is typed, so no
    database transaction stays open while the operator reads the authenticator."""
    from maq_api.db.session import Database

    assert isinstance(database, Database)
    password = prompt(f"Password of {args.username}: ")
    with database.session() as first:
        # A refusal is raised only AFTER the transaction commits: the failure count, lockout
        # and audit event must persist, exactly as on the web path (A-4).
        started, refusal = _attempt(lambda: service.enrol_host_start(first, args.username,
                                                                     password))  # fmt: skip
    if refusal is not None:
        raise refusal
    assert started is not None
    operator_id, uri, b32 = started
    out("Add this account to the authenticator (shown once; clear the terminal afterwards):")
    out(f"  {uri}")
    out(f"  secret: {b32}")
    code = prompt("Current 6-digit code: ").strip()
    with database.session() as second:
        codes, refusal = _attempt(lambda: service.enrol_host_confirm(second, operator_id, code))
    if refusal is not None:
        raise refusal
    assert codes is not None
    out("TOTP enrolled; every session of this operator was revoked. Recovery codes (store them "
        "offline; each works once):")  # fmt: skip
    for value in codes:
        out(f"  {value}")
    return 0


def _attempt(call: Callable[[], T]) -> tuple[T | None, AuthError | None]:
    try:
        return call(), None
    except AuthError as error:
        return None, error

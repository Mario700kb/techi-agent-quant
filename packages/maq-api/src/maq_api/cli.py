"""``maq-api``: run the dashboard API and manage its database.

maq-api serve [--host 127.0.0.1] [--port 8000] [--behind-proxy]
maq-api db upgrade | db current
maq-api ingest                  # read logs/cycles and the paper state once
maq-api fixtures seed | clear   # FIXTURE-labelled sample runs for UI work
maq-api secrets init | status | export-recovery | import-recovery | rotate-kek | retire-kek
maq-api admin create | reset-mfa | reset-password --username NAME; admin list
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from maq_api.secret_files import SettingsError
from maq_api.settings import ApiSettings, is_loopback_host


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="maq-api", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the API (and the built dashboard, if present)")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.add_argument("--reload", action="store_true", help="development auto-reload")
    serve.add_argument(
        "--behind-proxy", action="store_true",
        help="listen on a non-loopback address behind the trusted reverse proxy (D-42)",
    )  # fmt: skip
    serve.add_argument("--workers", type=int, default=1, help="must be 1 (in-process state)")
    db = sub.add_parser("db", help="database migrations and the SQLite -> PostgreSQL copy")
    db.add_argument("action", choices=["upgrade", "current", "copy"])
    db.add_argument("--source", help="copy: SQLite URL of a COPY of the source database")
    db.add_argument("--target", help="copy: URL of an EMPTY target database")
    db.add_argument("--dry-run", action="store_true", help="copy: inspect only")
    db.add_argument("--upgrade-target", action="store_true", help="copy: upgrade to head after")
    db.add_argument("--report", help="copy: write the JSON report to this file")
    sub.add_parser("ingest", help="ingest cycle files and the paper state once")
    fixtures = sub.add_parser("fixtures", help="FIXTURE-labelled sample analysis runs")
    fixtures.add_argument("action", choices=["seed", "clear"])
    from maq_api.security import admin_cli, secrets_cli

    secrets_cli.add_parser(sub)
    admin_cli.add_parser(sub)
    args = parser.parse_args(argv)

    try:
        settings = ApiSettings.from_env()
    except SettingsError as error:
        print(f"maq-api: configuration refused: {error}", file=sys.stderr)
        return 2
    if args.command == "serve":
        import os

        import uvicorn

        host = args.host or settings.host
        refusals = serve_refusals(settings, host=host, behind_proxy=args.behind_proxy,
                                  workers=args.workers, reload=args.reload)  # fmt: skip
        if refusals:
            for reason in refusals:
                print(f"maq-api serve refused: {reason}", file=sys.stderr)
            return 2
        if args.behind_proxy:
            os.environ["MAQ_API_BEHIND_PROXY"] = "1"  # read by create_app (stricter origins)
        uvicorn.run(
            "maq_api.app:create_app",
            factory=True,
            host=host,
            port=args.port or settings.port,
            reload=args.reload,
            workers=1,
            log_level="info",
            # The app applies the exact MAQ_API_TRUSTED_PROXIES list itself; uvicorn's default
            # trust of 127.0.0.1/::1 for X-Forwarded-* is switched off (ADR-0015 §5).
            proxy_headers=False,
            server_header=False,
        )
        return 0
    if args.command == "db" and args.action == "copy":
        return _db_copy(args)
    if args.command == "secrets":
        return secrets_cli.run(args, settings)
    if args.command == "admin":
        return admin_cli.run(args, settings)

    from maq_api.context import AppContext

    context = AppContext.create(settings)
    try:
        if args.command == "db":
            if args.action == "upgrade":
                context.database.upgrade()
            print(f"revision: {context.database.current_revision()} "
                  f"(head {context.database.head_revision()})")  # fmt: skip
            return 0
        context.database.upgrade()
        if args.command == "ingest":
            print(json.dumps(context.ingest().model_dump(), indent=2))
            return 0
        from maq_api import fixtures as sample

        with context.database.session() as session:
            if args.action == "seed":
                print(f"seeded {sample.seed(session, context.recorder)} FIXTURE run(s)")
            else:
                print(f"removed {sample.clear(session)} FIXTURE run(s)")
        return 0
    finally:
        context.database.dispose()


def _db_copy(args: argparse.Namespace) -> int:
    import os

    from maq_api.db.copy import CopyError, copy_database

    source = args.source
    target = args.target or os.environ.get("MAQ_DB_COPY_TARGET_URL")
    if not source or not target:
        print("maq-api db copy: --source and --target are required", file=sys.stderr)
        return 2
    try:
        report = copy_database(source, target, dry_run=args.dry_run,
                               upgrade_target=args.upgrade_target)  # fmt: skip
    except CopyError as error:
        print(f"maq-api db copy: refused: {error}", file=sys.stderr)
        return 2
    text = json.dumps(report.as_dict(), indent=2)
    if args.report:
        with open(args.report, "x", encoding="utf-8") as handle:  # never overwrite a report
            handle.write(text + "\n")
    print(text)
    return 0 if report.ok else 1


def serve_refusals(
    settings: ApiSettings, *, host: str, behind_proxy: bool, workers: int, reload: bool = False
) -> list[str]:
    """Why ``serve`` must not start (D-42, ADR-0015 §6; T-AUTH-15/16). Empty: allowed."""
    reasons: list[str] = []
    if workers != 1:
        reasons.append("--workers must be 1: sessions and rate limits are in-process state")
    loopback = is_loopback_host(host)
    if not loopback and not behind_proxy:
        reasons.append(f"a non-loopback bind ({host}) needs --behind-proxy")
    if not behind_proxy:
        return reasons
    if reload:
        reasons.append("--reload is a development option; not with --behind-proxy")
    if not settings.allowed_hosts_configured:
        reasons.append("MAQ_API_ALLOWED_HOSTS must be set explicitly")
    if not settings.trusted_proxies:
        reasons.append("MAQ_API_TRUSTED_PROXIES must name the proxy address")
    if not settings.public_origin:
        reasons.append("MAQ_API_PUBLIC_ORIGIN must be set")
    if settings.enable_docs:
        reasons.append("MAQ_API_ENABLE_DOCS is loopback-only")
    if settings.secrets_from_env:
        names = ", ".join(settings.secrets_from_env)
        reasons.append(f"secrets from environment variables ({names}); use *_FILE (D-32)")
    if settings.session_key is None:
        reasons.append("MAQ_API_SESSION_KEY_FILE must be set (CSRF key)")
    if sys.platform == "win32":
        reasons.append("the KEK file mode cannot be checked on Windows (ADR-0015 §10)")
    from maq_api.auth_readiness import auth_ready

    ready, why = auth_ready(settings)
    if not ready:
        reasons.append(why)
    return reasons


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

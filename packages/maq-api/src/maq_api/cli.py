"""``maq-api``: run the dashboard API and manage its database.

maq-api serve [--host 127.0.0.1] [--port 8000]
maq-api db upgrade | db current
maq-api ingest                  # read logs/cycles and the paper state once
maq-api fixtures seed | clear   # FIXTURE-labelled sample runs for UI work
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from maq_api.settings import ApiSettings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="maq-api", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the API (and the built dashboard, if present)")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.add_argument("--reload", action="store_true", help="development auto-reload")
    db = sub.add_parser("db", help="database migrations")
    db.add_argument("action", choices=["upgrade", "current"])
    sub.add_parser("ingest", help="ingest cycle files and the paper state once")
    fixtures = sub.add_parser("fixtures", help="FIXTURE-labelled sample analysis runs")
    fixtures.add_argument("action", choices=["seed", "clear"])
    args = parser.parse_args(argv)

    settings = ApiSettings.from_env()
    if args.command == "serve":
        import uvicorn

        host = args.host or settings.host
        if host not in ("127.0.0.1", "localhost", "::1"):
            print(
                f"WARNING: binding to {host}. The Phase 1 API has no authentication; "
                "expose it only on a trusted network.",
                file=sys.stderr,
            )
        uvicorn.run(
            "maq_api.app:create_app",
            factory=True,
            host=host,
            port=args.port or settings.port,
            reload=args.reload,
            log_level="info",
        )
        return 0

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


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

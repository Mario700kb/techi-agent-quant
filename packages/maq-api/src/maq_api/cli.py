"""``maq-api``: run the dashboard API and manage its database.

maq-api serve [--host 127.0.0.1] [--port 8000] [--behind-proxy]
maq-api db upgrade | db current
maq-api ingest                  # read logs/cycles and the paper state once
maq-api fixtures seed | clear   # FIXTURE-labelled sample runs for UI work
maq-api secrets init | status | export-recovery | import-recovery | rotate-kek | retire-kek
maq-api admin create | reset-mfa | reset-password | unlock | revoke-passkeys --username NAME; admin list
maq-api audit head              # "<id> <hash>" of the newest audit event (keep it off the DB)
maq-api audit verify-config [--anchor "<id> <hash>"]   # exit 1 if the chain was altered
maq-api ready [--json] [--require-postgres] [--no-auth]  # readiness (exit 0 ready, 1 not)
maq-api state snapshot --state-dir DIR --out DIR   # consistent copy of the api state (R5-B5)
maq-api service-identity create|list|disable ...   # MCI least-privilege service identities (no trading authority)
maq-api research-admin factor-study|ledger-snapshot --token-file F [--execute]   # as a service identity
maq-api research-campaign-jobs check | backfill [--execute] [--store DIR]
                                # P1-10 campaign -> job links: check is read only (exit 0 ok, 1 findings, 2 cannot
                                # run); backfill records the missing links (dry run unless --execute)
maq-api mt5 audit-servers [--json]   # read only: stored MT5 accounts whose server is NOT on the
                                # DEMO allowlist (masked logins, no secrets; exit 0 none, 1 found)
maq-api factory native-parity --m5-file F --native-file F --rule R [--out report.json]
                                # native M5/M15/H1 parity, read only (exit 0 PASS, 1 not PASS, 2 refused)
maq-api factory holdout-seal --file SEALED --rule R --exported-by NAME --sealed-by NAME [--note T] --out D.json
                                # OD-P5: the descriptor of the fresh protected export (no DB; never parses a bar;
                                # docs/phase-3/SF_PROTECTED_HOLDOUT_PROCEDURE.md)
maq-api factory holdout-register --descriptor D.json [--file SEALED] [--execute --approve-sha256 ID]
maq-api factory holdout-status --version V      # the promotion chain of a version (read only)
maq-api factory holdout-evaluate --version V --dataset ID --file SEALED
                                [--execute --confirm-version V]   # + MAQ_HOLDOUT_EVALUATION_AUTHORIZED=V
                                # the ONE-TIME protected hold-out evaluation; dry run by default (reads no bar)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from maq_api.secret_files import SettingsError
from maq_api.settings import ApiSettings, is_loopback_host

#: seconds between the turns of busy threads (``sys.setswitchinterval``; Python's default is 0.005)
SWITCH_INTERVAL_S = 0.0005


def main(argv: Sequence[str] | None = None) -> int:
    # WS-C read-only commands (no settings, no DB)
    ws_c = _ws_c_command(sys.argv[1:] if argv is None else argv)
    if ws_c is not None:
        return ws_c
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
    db.add_argument("action", choices=["upgrade", "current", "copy", "downgrade"])
    db.add_argument("--to", dest="to_revision",
                    help="downgrade: the older revision to return to (e.g. 0006 before an image rollback)")  # fmt: skip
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
    audit = sub.add_parser("audit", help="the config audit chain (hash-chained, append-only)")
    audit.add_argument("action", choices=["head", "verify-config"])
    audit.add_argument("--anchor", help='verify-config: "<id> <hash>" from an earlier `head`')
    ready = sub.add_parser("ready", help="readiness: database, schema at head, auth (R5-B2)")
    ready.add_argument("--json", action="store_true", help="machine-readable report")
    ready.add_argument("--require-postgres", action="store_true",
                       help="not ready unless MAQ_API_DATABASE_URL names PostgreSQL")  # fmt: skip
    ready.add_argument("--no-auth", action="store_true", help="skip the operator/KEK check")
    mt5 = sub.add_parser("mt5", help="MT5 accounts (read only)")
    mt5.add_argument("action", choices=["audit-servers"])
    mt5.add_argument("--json", action="store_true", help="machine-readable report")
    scalp = sub.add_parser("scalping", help="Scalping Experimental PAPER (read only)")
    scalp.add_argument("action", choices=["shadow-report"], help="shadow-report: the hypothetical observation of protocol 4 (never official)")
    scalp.add_argument("--file", help="the shadow database (default: MAQ_STATE_DIR/scalping-shadow-p4.sqlite)")
    state = sub.add_parser("state", help="the api state directory (kill switch, events.db)")
    state.add_argument("action", choices=["snapshot"])
    state.add_argument("--state-dir", help="the state directory (default: MAQ_STATE_DIR)")
    state.add_argument("--out", required=True, help="snapshot: an existing private directory")
    a7 = sub.add_parser(
        "a7",
        help="A7 offline intelligence: counterfactual, shadow A/B, V2 prompts (no DB, no AI call)",
    )
    a7.add_argument(
        "action",
        choices=["counterfactual", "shadow", "prompts", "experiment-plan", "record-experiment", "scorecard",
                 "scorecard-protocol", "scorecard-status", "scorecard-register", "scorecard-update", "scorecard-report"],
    )
    a7.add_argument("--input", type=Path, help="counterfactual/shadow: the dataset JSON file")
    a7.add_argument(
        "--fusion-config", type=Path, help="shadow: fusion_config.yaml (default: config/); scorecard: also a directory with "
        "the files of earlier fusion rules"
    )
    a7.add_argument("--display", type=Path, help="scorecard-update: also write what the dashboard shows to this file")
    a7.add_argument("--per-call", type=Path,
                    help="experiment-plan: recorded cost per call {agent: {avg, p90, model}}")  # fmt: skip
    rdata = sub.add_parser(
        "research-data",
        help="A6 historical datasets: inspect (no DB) or register (dry run unless --execute); the hold-out is refused "
             "from the header before any row is read",
    )  # fmt: skip
    rdata.add_argument("action", choices=["inspect", "register", "acquire", "acquisition-status", "feature-inspect",
                                          "feature-register"])  # fmt: skip
    rdata.add_argument("--file", type=Path,
                       help="inspect/register: a techi-mt5-export/1 or /2 file or techi-thirdparty-bars/1 bars")  # fmt: skip
    rdata.add_argument(
        "--feed", default="histdata", help="acquire: the third-party source (histdata)"
    )
    rdata.add_argument("--symbol", default="XAUUSD", help="acquire: the symbol")
    rdata.add_argument("--from", dest="month_from", help="acquire: first month YYYY-MM")
    rdata.add_argument("--to", dest="month_to", help="acquire: last month YYYY-MM")
    rdata.add_argument("--store", type=Path,
                       help="acquire/acquisition-status: the acquisition store (default MAQ_RESEARCH_ACQUISITION_DIR)")  # fmt: skip
    rdata.add_argument(
        "--limit", type=int, default=1, help="acquire --execute: partitions fetched in this run"
    )
    rdata.add_argument("--max-store-gb", type=float, default=5.0, help="acquire: store size limit")
    rdata.add_argument(
        "--reverify",
        action="store_true",
        help="acquire: re-derive quality and bars from the stored originals (no network)",
    )
    rdata.add_argument("--min-free-gb", type=float, default=15.0, help="acquire: free disk kept")
    rdata.add_argument("--source", default="operator export", help="where the file comes from")
    rdata.add_argument(
        "--provenance", default="", help="free text: terminal, account, how it was exported"
    )
    rdata.add_argument(
        "--timezone-rule", help="a VERIFIED D-SF-9 rule (otherwise TIMEZONE_UNVERIFIED)"
    )
    rdata.add_argument("--operator", help="register: the operator recording it (audited)")
    rdata.add_argument(
        "--execute", action="store_true", help="register: write the version (default: dry run)"
    )
    a7.add_argument("--key", help="record-experiment: the experiment's document key (e.g. exp1)")
    a7.add_argument("--operator", help="record-experiment: the operator recording it (audited)")
    a7.add_argument("--out", type=Path, help="write the report here instead of stdout")
    rfin = sub.add_parser(
        "research-financing",
        help="H7 swap/financing model: inspect a captured MT5 symbol specification (stdin: the # header of a "
             "TechiFactoryExport file, read up to the first bar row) or build a NEW cost profile with its financing "
             "model (dry run unless --execute --approve-sha256)",
    )  # fmt: skip
    rfin.add_argument("action", choices=["inspect", "build-profile"])
    rfin.add_argument("--profile", help="build-profile: the registered techi-cost-profile/3 key the new one extends")
    rfin.add_argument("--dataset", help="build-profile: a registered MT5-export research dataset key whose recorded "
                                        "symbol_spec_at_export is the specification (instead of stdin)")  # fmt: skip
    rfin.add_argument("--name", help="build-profile: the new profile's name (default: the source's + financing)")
    rfin.add_argument("--operator", help="build-profile --execute: the operator registering it (audited)")
    rfin.add_argument("--approve-sha256", help="build-profile --execute: the EXACT content sha256 of the dry run")
    rfin.add_argument("--execute", action="store_true", help="build-profile: register the new profile")
    revid = sub.add_parser(
        "research-evidence",
        help="P2-10 evidence consistency: DB index vs the content-addressed store (read only; exit 0 ok, 1 findings, 2 cannot run)",
    )
    revid.add_argument("action", choices=["check"])
    revid.add_argument("--store", type=Path, help="the evidence store (default MAQ_RESEARCH_EVIDENCE_DIR)")
    revid.add_argument("--kind", action="append", choices=["bundles", "legacy", "packages"], dest="kinds",
                       help="check: store kind (repeatable; default bundles)")  # fmt: skip
    rcjobs = sub.add_parser(
        "research-campaign-jobs",
        help="P1-10 campaign -> job links: check (read only; exit 0 ok, 1 findings, 2 cannot run) or backfill (dry run "
             "unless --execute)",
    )  # fmt: skip
    rcjobs.add_argument("action", choices=["check", "backfill"])
    rcjobs.add_argument("--store", type=Path, help="the research input store (default MAQ_RESEARCH_STORE_DIR)")
    rcjobs.add_argument("--execute", action="store_true", help="backfill: write the missing links (default: dry run)")
    rscalp = sub.add_parser(
        "research-scalp",
        help="R1-R4 preregistered scalping study: grid|plan (offline), submit and register-evidence (dry run unless "
             "--execute), evaluate (read only)",
    )  # fmt: skip
    rscalp.add_argument("action", choices=["grid", "plan", "submit", "evaluate", "register-evidence"])
    rscalp.add_argument("--stage", choices=["development", "robustness"], default="development")
    rscalp.add_argument("--dataset", help="the registered third-party M1 dataset sha256 of the stage")
    rscalp.add_argument("--development-dataset", help="robustness: the development dataset (default --dataset)")
    rscalp.add_argument("--costs", action="append", metavar="SCENARIO=SHA256",
                        help="a costs/2 file of the Raw profile per scenario (base, spread_x1_5, spread_x2, "
                             "slippage_x2, combined_stress)")  # fmt: skip
    rscalp.add_argument("--store", type=Path, help="submit: the research input store (default MAQ_RESEARCH_STORE_DIR)")
    rscalp.add_argument("--execute", action="store_true",
                        help="submit: write the variant files and queue the jobs; register-evidence: link the trials")  # fmt: skip
    rscalp.add_argument("--operator", help="register-evidence --execute: the operator the experiment is written for")
    from maq_api import service_cli

    service_cli.register(sub)  # MCI: service identities + research administration (host only)
    rnative = sub.add_parser(
        "research", help="H8 native MT5 research chain (offline, no DB): research native capability|plan|compare|executor"
    )
    rnative.add_argument("group", choices=["native"])
    rnative.add_argument("action", choices=["capability", "plan", "compare", "executor"])
    rnative.add_argument("--spec-file", type=Path, help="capability/plan: the registered techi-strategy JSON spec")
    rnative.add_argument("--version-id", help="plan: the version id (default: the spec's content hash)")
    rnative.add_argument("--ex5-sha256", help="plan: the allow-listed research EX5 sha256")
    rnative.add_argument("--ex5-file", type=Path, help="plan: the EX5 file (its sha256 must equal --ex5-sha256)")
    rnative.add_argument("--allowlist", type=Path, default=Path("config/research/ex5_allowlist.json"))
    rnative.add_argument("--package-id", help="plan: package id")
    rnative.add_argument("--symbol", default="XAUUSD")
    rnative.add_argument("--period", default="M15")
    rnative.add_argument("--from", dest="nfrom", help="plan: tester FromDate YYYY-MM-DD")
    rnative.add_argument("--to", dest="nto", help="plan: tester ToDate YYYY-MM-DD (<= 2026-08-08)")
    rnative.add_argument("--out", type=Path, help="plan: output directory")
    rnative.add_argument("--timezone-rule", help="plan: the server's recorded D-SF-9 rule (EA input InpTimezoneRule)")
    rnative.add_argument("--sizing-commission-per-lot", type=float, default=0.0,
                         help="plan: round-turn commission per lot used only in the EA's position size")
    rnative.add_argument("--session-clock", default="none", choices=["none", "server", "new_york"],
                         help="plan (filters.rollover server_session_window only): the cost profile's session clock")
    rnative.add_argument("--session-close-minute", type=int, default=0, help="plan: the profile's break close minute")
    rnative.add_argument("--session-open-minute", type=int, default=0, help="plan: the profile's reopen minute")
    rnative.add_argument("--session-source-sha256", default="", help="plan: sha256 of the registered cost profile")
    rnative.add_argument("--python", type=Path, help="compare: docker_engine evidence manifest JSON")
    rnative.add_argument("--native", type=Path, help="compare: mt5_native_tester evidence manifest JSON")
    factory = sub.add_parser(
        "factory", help="Strategy Factory evidence (host only; reads files on stdin)"
    )
    factory.add_argument(
        "action",
        choices=["evidence-mt5", "broker-costs", "timezone", "spread-profile", "status",
                 "record-trial", "verify-chain", "record-analysis", "campaign-create",
                 "campaign-status", "campaign-freeze", "generate", "register-candidates",
                 "campaign-snapshot", "campaign-snapshot-show", "record-campaign", "generator-change",
                 "chain-attest", "market-research", "generate-preview", "native-parity",
                 "campaign-preview", "raw-cost-model", "holdout-seal", "holdout-register",
                 "holdout-status", "holdout-evaluate"],
    )  # fmt: skip
    factory.add_argument("--version", help="the registered strategy version id")
    factory.add_argument("--campaign", help="campaign-*/generate: the campaign name")
    factory.add_argument(
        "--confirm-paid-call", action="store_true",
        help="generate: confirm ONE paid AI call inside the campaign budget",
    )  # fmt: skip
    factory.add_argument(
        "--approve-budget-usd", type=float,
        help="campaign-create: the operator's approval of a budget ABOVE the default caps (2.00 USD / 32 000 "
        "output tokens): the exact budget.max_usd of the pre-registration's budget.operator_override",
    )  # fmt: skip
    factory.add_argument(
        "--approve-sha256",
        help="raw-cost-model --execute: the operator's approval of the EXACT techi-cost-profile/2 document "
        "(its sha256, as printed by the dry run)",
    )
    factory.add_argument("--analysis-sha256", help="record-analysis: sha256 of the file on stdin")
    factory.add_argument(
        "--engine-commit", help="campaign-snapshot: the engine commit that will evaluate it"
    )
    factory.add_argument(
        "--bundle-sha256", help="record-campaign: sha256 of the results bundle on stdin"
    )
    factory.add_argument("--reason", help="generator-change: why the generator contract changed")
    factory.add_argument(
        "--out",
        help="market-research: also write the whole snapshot JSON to this file; "
        "generate-preview: write the request JSON to this file; "
        "native-parity: write the whole parity report JSON to this file",
    )
    factory.add_argument(
        "--out-canonical",
        help="generate-preview / campaign-preview: write the EXACT canonical request bytes (sorted keys, no "
        "whitespace) to this file; their sha256 is request_sha256 (nothing is sent)",
    )
    factory.add_argument(
        "--timeframe", choices=["M5", "M15", "H1"],
        help="market-research: the bars of the snapshot (default: the template's timeframe); M15/H1 are "
        "DERIVED from the M5 export (techi-aggregate/1, not broker-verified; techi-market-research/2)",
    )  # fmt: skip
    factory.add_argument(
        "--research-format", type=int, choices=[1, 2],
        help="market-research on M5: techi-market-research/1 (default, unchanged) or /2",
    )  # fmt: skip
    factory.add_argument(
        "--m5-file", help="native-parity: the registered M5 export (techi-mt5-export/1)"
    )
    factory.add_argument(
        "--native-file", help="native-parity: the native M5/M15/H1 export (techi-mt5-export/2)"
    )
    factory.add_argument("--m5-sha256", help="native-parity: expected sha256 of --m5-file")
    factory.add_argument(
        "--native-sha256", help="native-parity: expected sha256 of --native-file (as recorded)"
    )
    factory.add_argument("--row", type=int, help="chain-attest: the evidence row to attest")
    factory.add_argument(
        "--artifact-sha256", help="chain-attest: sha256 of the official artifact on stdin"
    )
    factory.add_argument(
        "--authorization", help="chain-attest: the operator authorization text (recorded)"
    )
    factory.add_argument(
        "--commission-per-lot", type=float, help="broker-costs: round trip, per lot"
    )
    factory.add_argument("--currency", default="USD")
    factory.add_argument(
        "--source", default="", help="broker-costs: where the commission comes from"
    )
    factory.add_argument(
        "--operator", default="host", help="who records it (stored with the evidence)"
    )
    factory.add_argument(
        "--server", help="broker-costs / timezone / status: the broker server (export header)"
    )
    factory.add_argument(
        "--rule",
        help="timezone: the server time-zone rule (closed set); "
        "native-parity: the server's RECORDED D-SF-9 rule",
    )
    factory.add_argument(
        "--ticks-file", help="evidence-mt5: an MT5 tick export of the same server, for C-07"
    )
    factory.add_argument("--ticks-server", help="evidence-mt5: the server of the tick export")
    factory.add_argument(
        "--account-type", choices=["standard", "raw"], help="spread-profile: the account type"
    )
    factory.add_argument(
        "--representativeness", choices=["confirmed", "unconfirmed"],
        help="spread-profile: are these quotes the account type's executable prices?",
    )  # fmt: skip
    factory.add_argument(
        "--markup-live-log", help="spread-profile: a live quote log of the account"
    )
    factory.add_argument("--markup-history", help="spread-profile: the history of the same period")
    factory.add_argument(
        "--trial-sha256", help="record-trial: the sha256 of the trial file given on stdin"
    )
    factory.add_argument(
        "--execute", action="store_true",
        help="record-trial: write the row (without it: every check, then nothing is written)",
    )  # fmt: skip
    factory.add_argument(
        "--descriptor",
        help="holdout-register: the sealed hold-out descriptor (techi-holdout-dataset/1 JSON)",
    )
    factory.add_argument("--dataset", help="holdout-evaluate: the registered sealed dataset id")
    factory.add_argument(
        "--exported-by", help="holdout-seal: who ran TechiFactoryExport.mq5 (recorded)"
    )
    factory.add_argument("--sealed-by", help="holdout-seal: who sealed the file (recorded)")
    factory.add_argument(
        "--note", default="", help="holdout-seal: a note recorded in the provenance"
    )
    factory.add_argument(
        "--file",
        help="holdout-register / holdout-evaluate: the SEALED file (register: size checked, never read)",
    )
    factory.add_argument(
        "--confirm-version",
        help="holdout-evaluate --execute: repeat the exact version id (the one-time evaluation is irreversible)",
    )
    args = parser.parse_args(argv)
    if args.command == "a7" and args.action not in _A7_DB:  # offline: no settings, no DB
        return _a7(args)
    if args.command == "research-data" and args.action in (
        "acquire",
        "acquisition-status",
    ):  # no DB
        return _research_acquire(args)
    if args.command == "research":  # offline: no settings, no DB
        return _research_native(args)
    if args.command == "research-scalp" and args.action in ("grid", "plan"):  # offline: no settings, no DB
        from maq_api.research import scalp_cli

        return scalp_cli.run(args, None, None)
    if args.command == "research-data" and args.action == "inspect":  # offline: no settings, no DB
        return _research_data(args, None)
    if args.command == "research-data" and args.action == "feature-inspect":  # offline: no settings, no DB
        return _research_features(args, None)
    if args.command == "research-financing" and args.action == "inspect":  # offline: no settings, no DB
        return _research_financing(args, None)

    from maq_api import logging_setup

    # R5-B3 (MAQ_LOG_FORMAT / MAQ_LOG_LEVEL). Applied by uvicorn for `serve` only: the other
    # commands print their result on stdout and leave the caller's logging alone.
    log_config = logging_setup.logging_config(
        logging_setup.log_format(os.environ), logging_setup.log_level(os.environ)
    )
    try:
        settings = ApiSettings.from_env()
    except SettingsError as error:
        print(f"maq-api: configuration refused: {error}", file=sys.stderr)
        return 2
    if args.command == "serve":
        import uvicorn

        host = args.host or settings.host
        port = settings.port if args.port is None else args.port
        refusals = serve_refusals(settings, host=host, behind_proxy=args.behind_proxy,
                                  workers=args.workers, reload=args.reload)  # fmt: skip
        if not 1 <= port <= 65535:
            refusals.append(f"--port {port} is outside 1-65535")
        if refusals:
            for reason in refusals:
                print(f"maq-api serve refused: {reason}", file=sys.stderr)
            return 2
        if args.behind_proxy:
            os.environ["MAQ_API_BEHIND_PROXY"] = "1"  # read by create_app (stricter origins)
        # create_app re-reads the settings from the environment, and the loopback origins that
        # HostOriginGuard accepts carry the port. Without this, `--port 8765` served on 8765
        # but only allowed Origin http://127.0.0.1:8000, so every POST got 403 origin_refused.
        os.environ["MAQ_API_PORT"] = str(port)
        # the engines share this process with the pages: after each database answer a thread waits up to one interval for
        # every busy thread, so at Python's 5 ms one heavy page made a Scalping pass "slow" and stopped its entries
        sys.setswitchinterval(SWITCH_INTERVAL_S)
        uvicorn.run(
            "maq_api.app:create_app",
            factory=True,
            host=host,
            port=port,
            reload=args.reload,
            workers=1,
            # The app applies the exact MAQ_API_TRUSTED_PROXIES list itself; uvicorn's default
            # trust of 127.0.0.1/::1 for X-Forwarded-* is switched off (ADR-0015 §5).
            proxy_headers=False,
            server_header=False,
            ws="none",  # the api serves no WebSocket (MT-4 made the library available); the dashboard's live channel is SSE
            # One formatter for uvicorn and the app; uvicorn's access log (with the query
            # string) is replaced by the api's own (RequestContextMiddleware).
            log_config=log_config,
            access_log=False,
        )
        return 0
    if args.command == "db" and args.action == "copy":
        return _db_copy(args)
    if args.command == "db" and args.action == "downgrade":
        return _db_downgrade(args, settings)
    if args.command == "secrets":
        return secrets_cli.run(args, settings)
    if args.command == "admin":
        return admin_cli.run(args, settings)
    if args.command == "audit":
        return _audit(args, settings)
    if args.command == "mt5":
        return _mt5(args, settings)
    if args.command == "ready":
        return _ready(args, settings)
    if args.command == "state":
        return _state(args, settings)
    if args.command == "scalping":
        from maq_api.scalping import shadow

        file = Path(args.file) if args.file else shadow.path()
        if file is None or not file.is_file():
            print("no shadow observation here (MAQ_STATE_DIR/scalping-shadow-p4.sqlite)", file=sys.stderr)
            return 3
        print(json.dumps(shadow.report(file), indent=1, default=str))
        return 0
    if args.command == "factory":
        return _factory(args, settings)
    if args.command == "a7" and args.action != "record-experiment":
        return _a7_scorecard(args, settings)
    if args.command == "a7":
        return _a7_record(args, settings)
    if args.command == "research-data" and args.action == "feature-register":
        return _research_features(args, settings)
    if args.command == "research-data":
        return _research_data(args, settings)
    if args.command == "research-financing":
        return _research_financing(args, settings)
    if args.command == "research-evidence":
        store = args.store or settings.research_evidence_dir
        if store is None:
            print("maq-api research-evidence: --store or MAQ_RESEARCH_EVIDENCE_DIR is required", file=sys.stderr)
            return 2
        from maq_api.research import evidence_check

        return evidence_check.run(settings.database_url, store, args.kinds)
    if args.command in ("service-identity", "research-admin"):
        from maq_api import service_cli as svc

        return svc.run(args, settings.database_url)
    if args.command == "research-scalp":
        from maq_api.research import scalp_cli

        return scalp_cli.run(args, settings.database_url, args.store or settings.research_store_dir)
    if args.command == "research-campaign-jobs":
        from maq_api.research import campaign_jobs

        return campaign_jobs.run(settings.database_url, args.store or settings.research_store_dir, args.action,
                                 execute=args.execute)  # fmt: skip

    from maq_api.context import AppContext

    # Host commands (db upgrade, ingest, seed, clear) never get the serving API's DB timeouts (AQ #16).
    context = AppContext.create(settings, db_timeouts=False)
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
    from maq_api.db.copy import CopyError, copy_database

    source = args.source
    target = args.target or os.environ.get("MAQ_DB_COPY_TARGET_URL")
    if not source or not target:
        print("maq-api db copy: --source and --target are required", file=sys.stderr)
        return 2
    if args.report and os.path.exists(args.report):  # checked before anything is copied
        print(f"maq-api db copy: refused: {args.report} exists (reports are never overwritten)",
              file=sys.stderr)  # fmt: skip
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


def _mt5(args: argparse.Namespace, settings: ApiSettings) -> int:
    """``mt5 audit-servers``: READ ONLY (F-04). Lists stored MT5 accounts whose trade server is
    not on the DEMO allowlist, with masked logins and without any credential content. Remove
    them in Settings -> MT5 accounts (Delete); this command never changes anything.
    Exit 0 = none, 1 = some found (live rows), 2 = cannot check."""
    from sqlalchemy import inspect

    from maq_api.db.session import Database
    from maq_api.services.mt5_accounts import servers_off_allowlist

    database = Database(settings.database_url)
    try:
        if "broker_accounts" not in inspect(database.engine).get_table_names():
            print("maq-api mt5: no broker_accounts table", file=sys.stderr)
            return 2
        with database.session() as session:
            rows = servers_off_allowlist(session, frozenset(settings.mt5_demo_servers))
            session.rollback()  # read only
    finally:
        database.dispose()
    allowed = sorted(settings.mt5_demo_servers)
    live = [row for row in rows if not row["deleted"]]
    if args.json:
        print(json.dumps({"demo_servers": allowed, "off_allowlist": rows}, indent=2))
    else:
        print(f"DEMO server allowlist: {', '.join(allowed)}")
        if not rows:
            print("no stored MT5 account is on another server")
        for row in rows:
            state = "DELETED (sealed password kept)" if row["deleted"] else (
                "ACTIVE" if row["is_active"] else "stored")  # fmt: skip
            print(f"- {row['id'][:8]}  {row['label']!r}  server={row['server']}  "
                  f"login={row['login_masked']}  {state}  status={row['status']}  "
                  f"password_stored={'yes' if row['credential_stored'] else 'no'}")  # fmt: skip
        if live:
            print(f"{len(live)} live account(s) off the allowlist: remove them in Settings -> MT5 "
                  "accounts (Delete). They can no longer be activated.")  # fmt: skip
    return 1 if live else 0


def _audit(args: argparse.Namespace, settings: ApiSettings) -> int:
    """Read-only. Exit 0 = intact, 1 = altered, 2 = cannot check."""
    from sqlalchemy import inspect

    from maq_api.db.session import Database
    from maq_api.security import audit

    try:
        anchor = audit.Anchor.parse(args.anchor) if args.anchor else None
    except ValueError as error:
        print(f"maq-api audit: {error}", file=sys.stderr)
        return 2
    database = Database(settings.database_url)
    try:
        if "config_audit_events" not in inspect(database.engine).get_table_names():
            print("maq-api audit: no audit table (migration 0004 not applied)", file=sys.stderr)
            return 2
        with database.session() as session:
            if args.action == "head":
                print(audit.head(session) or "empty")
                return 0
            report = audit.verify_chain(session, anchor)
    finally:
        database.dispose()
    if report.ok:
        print(f"audit chain intact: {report.events} events" + (f", anchor {anchor.id} matches"
                                                               if anchor else ""))  # fmt: skip
        return 0
    where = f"event id {report.first_bad_id}, " if report.first_bad_id is not None else ""
    print(f"audit chain ALTERED: {report.reason} ({where}{report.events} events read)",
          file=sys.stderr)  # fmt: skip
    return 1


def _ready(args: argparse.Namespace, settings: ApiSettings) -> int:
    from maq_api.readiness import check_readiness

    require = args.require_postgres or os.environ.get("MAQ_API_REQUIRE_POSTGRES") == "1"
    report = check_readiness(settings, require_postgres=require, check_auth=not args.no_auth)
    if args.json:
        print(json.dumps(report.as_dict(), sort_keys=True))
    else:
        for name, check in report.checks.items():
            print(f"{name}: {'ok' if check.ok else 'FAIL'} ({check.detail})")
        print("ready" if report.ready else "NOT READY")
    return 0 if report.ready else 1


CAMPAIGN_ACTIONS = ("campaign-create", "campaign-status", "campaign-freeze", "generate", "register-candidates",
                    "campaign-snapshot", "campaign-snapshot-show", "record-campaign", "generator-change",
                    "generate-preview", "campaign-preview")  # fmt: skip


def _factory(args: argparse.Namespace, settings: ApiSettings) -> int:
    """SF-2 evidence, host only: ``docker exec -i techi-api-1 maq-api factory evidence-mt5
    --version <id> < export.csv``. Research records only; nothing is traded."""
    from maq_api.db.session import Database
    from maq_api.factory import evidence, mt5_export

    if args.action == "native-parity":
        return _native_parity(args)
    if args.action in CAMPAIGN_ACTIONS:
        return _factory_campaign(args, settings)
    if args.action in HOLDOUT_ACTIONS:
        return _factory_holdout(args, settings)
    if not args.version:
        print(f"maq-api factory {args.action}: --version is required", file=sys.stderr)
        return 2
    database = Database(settings.database_url)
    try:
        with database.session() as session:
            if args.action == "evidence-mt5":
                if args.ticks_file:
                    # the tick file is streamed (one pass, never loaded whole)
                    with open(args.ticks_file, "rb") as ticks:
                        result: Any = evidence.mt5_evidence(
                            session, args.version, sys.stdin.buffer.read(), args.operator,
                            ticks=ticks, ticks_server=args.ticks_server,
                        )  # fmt: skip
                else:
                    result = evidence.mt5_evidence(
                        session, args.version, sys.stdin.buffer.read(), args.operator
                    )
            elif args.action == "broker-costs":
                if args.commission_per_lot is None:
                    print(
                        "maq-api factory broker-costs: --commission-per-lot is required",
                        file=sys.stderr,
                    )
                    return 2
                row = evidence.broker_costs(session, args.version, server=args.server or "",
                                            commission_per_lot=args.commission_per_lot,
                                            currency=args.currency, source=args.source, operator=args.operator)  # fmt: skip
                result = {"trial": row.id, "verdict": row.verdict, "result": row.result}
            elif args.action == "timezone":
                tz = evidence.timezone_rule(session, args.version, server=args.server or "",
                                            rule=args.rule or "", source=args.source,
                                            operator=args.operator)  # fmt: skip
                result = {"trial": tz.id, "verdict": tz.verdict, "settings": tz.settings}
            elif args.action == "spread-profile":
                if not args.account_type or not args.representativeness:
                    print(
                        "maq-api factory spread-profile: --account-type and "
                        "--representativeness are required",
                        file=sys.stderr,
                    )
                    return 2
                markup = None
                if args.markup_live_log or args.markup_history:
                    if not (args.markup_live_log and args.markup_history):
                        print("maq-api factory spread-profile: --markup-live-log and --markup-history "
                              "go together", file=sys.stderr)  # fmt: skip
                        return 2
                    from pathlib import Path

                    markup = (
                        Path(args.markup_live_log).read_bytes(),
                        Path(args.markup_history).read_bytes(),
                    )
                # the tick file is streamed from stdin line by line (never read whole)
                sp = evidence.spread_profile_evidence(
                    session, args.version, sys.stdin.buffer, server=args.server or "",
                    account_type=args.account_type, representativeness=args.representativeness,
                    source=args.source, operator=args.operator, markup=markup,
                )  # fmt: skip
                res = sp.result or {}
                result = {"trial": sp.id, "verdict": sp.verdict, "settings": sp.settings,
                          **{k: res.get(k) for k in ("sha256", "first", "last", "trading_days",
                                                      "integrity", "overall", "profile_sha256",
                                                      "base_profile_sha256", "markup",
                                                      "problems", "profile")}}  # fmt: skip
            elif args.action == "record-trial":
                if not args.trial_sha256:
                    print(
                        "maq-api factory record-trial: --trial-sha256 is required", file=sys.stderr
                    )
                    return 2
                _row, result = evidence.record_backtest_trial(
                    session, args.version, sys.stdin.buffer.read(), expected_sha256=args.trial_sha256,
                    source=args.source, operator=args.operator,
                )  # fmt: skip
                result["dry_run"] = not args.execute
                if not args.execute:
                    session.rollback()  # every check ran; nothing is written
            elif args.action == "record-analysis":
                if not args.analysis_sha256 or not args.trial_sha256:
                    print(
                        "maq-api factory record-analysis: --analysis-sha256 and --trial-sha256 are required",
                        file=sys.stderr,
                    )
                    return 2
                _row, result = evidence.record_analysis(
                    session, args.version, sys.stdin.buffer.read(), expected_sha256=args.analysis_sha256,
                    trial_sha256=args.trial_sha256, source=args.source, operator=args.operator,
                )  # fmt: skip
                result["dry_run"] = not args.execute
                if not args.execute:
                    session.rollback()
            elif args.action == "chain-attest":
                # v03.4.3: one row-specific signed-zero attestation (dry run unless --execute)
                from maq_api.db.models import FactoryTrial

                target = session.get(FactoryTrial, args.row) if args.row else None
                if target is None or target.strategy_version_id != args.version:
                    raise evidence.EvidenceError("--row must be an evidence row of --version")
                result = evidence.attest_signed_zero(
                    session, args.row, sys.stdin.buffer.read(), artifact_sha256=args.artifact_sha256 or "",
                    authorization=args.authorization or "", operator=args.operator,
                )  # fmt: skip
                result["dry_run"] = not args.execute
                if not args.execute:
                    session.rollback()
            elif args.action == "market-research":
                # v03.4.4 (R-2): the in-sample market-research snapshot (dry run unless --execute)
                result = _market_research(session, args, sys.stdin.buffer.read())
                if not args.execute:
                    session.rollback()
            elif args.action == "raw-cost-model":
                # v03.5: the IC Raw cost model (techi-cost-profile/2) from recorded data only; dry run unless
                # --execute, and recorded only with --approve-sha256 of the exact document
                from maq_api.factory import cost_models

                doc = cost_models.build_raw(session, args.version, args.server or "")
                digest = cost_models.sha256(doc)
                result = {"sha256": digest, "format": doc["format"], "kind": doc["kind"],
                          "server": doc["server"], "unverified_assumptions": doc["unverified_assumptions"],
                          "assumptions": doc["assumptions"], "dry_run": not args.execute,
                          "already_recorded": cost_models.find(session, digest) is not None,
                          "approve_with": f"--execute --approve-sha256 {digest}"}  # fmt: skip
                if args.execute:
                    row = cost_models.record(session, doc, approve_sha256=args.approve_sha256,
                                             operator=args.operator)  # fmt: skip
                    result.update({"row": row.id, "row_hash": row.row_hash})
                else:
                    session.rollback()
            elif args.action == "verify-chain":
                result = evidence.verify_chain(session)
                session.rollback()
            else:
                result = evidence.status(session, args.version, args.server)
    except (evidence.EvidenceError, mt5_export.ExportError, OSError, ValueError) as error:
        print(f"maq-api factory {args.action}: refused: {error}", file=sys.stderr)
        return 2
    finally:
        database.dispose()
    print(json.dumps(result, sort_keys=True, default=str, indent=1))
    return 0


HOLDOUT_ACTIONS = ("holdout-seal", "holdout-register", "holdout-status", "holdout-evaluate")


def _holdout_seal(args: argparse.Namespace, settings: ApiSettings) -> int:
    """OD-P5 ``holdout-seal``: the descriptor of a fresh protected TechiFactoryExport file. No database, no
    registration. Never parses a bar (sha256 + size + counted lines; the ``#`` header only). Writes the descriptor
    to ``--out`` (never overwrites; mode 0444) and prints its dataset id and the next commands."""
    from maq_api.factory import holdout_dataset

    if not (args.file and args.rule and args.exported_by and args.sealed_by and args.out):
        print("maq-api factory holdout-seal: --file, --rule, --exported-by, --sealed-by and --out are required",
              file=sys.stderr)  # fmt: skip
        return 2
    try:
        desc = holdout_dataset.seal(args.file, rule=args.rule, exported_by=args.exported_by,
                                    sealed_by=args.sealed_by, note=args.note,
                                    demo_servers=tuple(settings.mt5_demo_servers))  # fmt: skip
        with open(args.out, "xb") as handle:  # a descriptor is never overwritten
            handle.write(desc.canonical() + b"\n")
        os.chmod(args.out, 0o444)
    except (holdout_dataset.HoldoutDatasetError, OSError, ValueError) as error:
        print(f"maq-api factory holdout-seal: refused: {error}", file=sys.stderr)
        return 2
    dataset_id = desc.dataset_id()
    print(json.dumps({**holdout_dataset.verify(desc), "descriptor": args.out, "bars_parsed": 0,
                      "next": [f"maq-api factory holdout-register --descriptor {args.out} --file <sealed file>",
                               f"maq-api factory holdout-register --descriptor {args.out} --file <sealed file> "
                               f"--execute --approve-sha256 {dataset_id}"]}, sort_keys=True, indent=1))  # fmt: skip
    return 0


def _factory_holdout(args: argparse.Namespace, settings: ApiSettings, environ: Any = None) -> int:
    """v03.5.1 protected hold-out, host only. ``holdout-register`` records a sealed descriptor (never reads
    the file); ``holdout-evaluate`` is the ONE-TIME evaluation: a dry run (default) checks every guard and the
    recorded inputs and reads no bar; ``--execute`` also needs ``--confirm-version <id>`` and
    ``MAQ_HOLDOUT_EVALUATION_AUTHORIZED=<id>``. Synthetic descriptors are refused here (tests only).
    Exit 0 done/ready, 2 refused or blocked."""
    from pathlib import Path

    from maq_api.db.session import Database
    from maq_api.factory import holdout, holdout_dataset, lifecycle, promotion

    env = os.environ if environ is None else environ
    if args.action == "holdout-seal":
        return _holdout_seal(args, settings)
    database = Database(settings.database_url)
    result: dict[str, Any]
    try:
        if args.action == "holdout-register":
            if not args.descriptor:
                print("maq-api factory holdout-register: --descriptor is required", file=sys.stderr)
                return 2
            desc = holdout_dataset.parse(Path(args.descriptor).read_bytes())
            if (
                desc.synthetic and args.execute
            ):  # a synthetic descriptor: verified, never registered here
                raise holdout_dataset._refuse("promotion.holdout_dataset_synthetic")
            result = {**holdout_dataset.verify(desc, args.file), "dry_run": not args.execute,
                      "approve_with": f"--execute --approve-sha256 {desc.dataset_id()}"}  # fmt: skip
            with database.session() as session:
                result["already_registered"] = (
                    holdout_dataset.find(session, desc.dataset_id()) is not None
                )
                if args.execute:
                    if (args.approve_sha256 or "").strip().lower() != desc.dataset_id():
                        raise ValueError(
                            "--approve-sha256 must be the exact dataset id printed by the dry run"
                        )
                    if not result["ok"]:
                        raise ValueError("; ".join(result["problems"]))
                    row = holdout_dataset.register(session, desc, actor=None)
                    result["registered"] = holdout_dataset.view(row)
                else:
                    session.rollback()
        elif not args.version:
            print(f"maq-api factory {args.action}: --version is required", file=sys.stderr)
            return 2
        elif args.action == "holdout-status":
            with database.session() as session:
                result = promotion.chain(session, args.version)
                session.rollback()
        else:
            if not (args.dataset and args.file):
                print(
                    "maq-api factory holdout-evaluate: --dataset and --file are required",
                    file=sys.stderr,
                )
                return 2
            if (
                not holdout_dataset.engine_available()
            ):  # the release image: refused before any claim or read
                raise holdout_dataset.engine_refusal()
            holdout_eval = holdout_dataset.engine_module(
                "holdout_eval"
            )  # engine-only (not in the release image)

            source = holdout_dataset.SealedHoldoutSource(database, args.dataset, args.version, args.file,
                                                         rule="", environ=env)  # fmt: skip
            blocked: list[str] = []
            with database.session() as session:  # read only: every guard, no claim, no bar
                inputs, rule = holdout_eval.gather_inputs(session, args.version)
                try:
                    holdout.guard(
                        session, args.version, source=source, environ=env, allow_synthetic=False
                    )
                except holdout.HoldoutError as error:
                    if error.code != "holdout_not_authorized":
                        raise
                    blocked.append(str(error))
                found = holdout_dataset.find(session, args.dataset)
                assert found is not None
                desc = holdout_dataset.Descriptor.model_validate(found.descriptor)
                check = holdout_dataset.verify(desc, args.file)
                blocked += check["problems"]
                state = lifecycle.version_state(session, args.version).state
                session.rollback()
            result = {"version_id": args.version, "state": state, "dataset": check, "rule": rule,
                      "runs": [{"scenario": r.scenario, "slippage": r.slippage, "gate": r.gate} for r in inputs.runs],
                      "recorded_n": len(inputs.prior_trial_sharpes), "basis": inputs.basis,
                      "authorized": env.get(holdout.AUTH_ENV, "") == args.version, "blocked": blocked,
                      "dry_run": not args.execute, "bars_read": 0,
                      "execute_with": f"{holdout.AUTH_ENV}={args.version} maq-api factory holdout-evaluate "
                                      f"--version {args.version} --dataset {args.dataset} --file <sealed file> "
                                      f"--execute --confirm-version {args.version}"}  # fmt: skip
            if args.execute:
                if args.confirm_version != args.version:
                    raise ValueError(
                        "--confirm-version must repeat the exact --version (the evaluation runs once)"
                    )
                if blocked:
                    raise ValueError("; ".join(blocked))
                source.rule = rule
                outcome = holdout.evaluate(database, args.version, source=source,
                                           evaluator=holdout_eval.protocol_evaluator(inputs), actor=None,
                                           environ=env, allow_synthetic=False)  # fmt: skip
                result = {**outcome, "bars_read": source.reads, "dry_run": False}
            elif blocked:
                print(json.dumps(result, sort_keys=True, default=str, indent=1))
                return 2
    except (
        lifecycle.VersionLifecycleError,
        lifecycle.UnknownVersionError,
        OSError,
        ValueError,
    ) as error:
        print(f"maq-api factory {args.action}: refused: {error}", file=sys.stderr)
        return 2
    finally:
        database.dispose()
    print(json.dumps(result, sort_keys=True, default=str, indent=1))
    return 0


def _native_parity(args: argparse.Namespace) -> int:
    """Native broker M5/M15/H1 parity (host only, read only, no database): exit 0 PASS, 1 FAIL or
    INVESTIGATE, 2 refused. The full report goes to ``--out``; the summary is printed."""
    import hashlib
    from pathlib import Path

    from maq_api.factory import mt5_export
    from maq_api.factory import native_parity as npar

    if not (args.m5_file and args.native_file and args.rule):
        print("maq-api factory native-parity: --m5-file, --native-file and --rule are required",
              file=sys.stderr)  # fmt: skip
        return 2
    try:
        m5, native = Path(args.m5_file).read_bytes(), Path(args.native_file).read_bytes()
        for name, data, expected in (("--m5-file", m5, args.m5_sha256),
                                     ("--native-file", native, args.native_sha256)):  # fmt: skip
            actual = hashlib.sha256(data).hexdigest()
            if expected and actual != expected.strip().lower():
                raise npar.ParityError(f"{name} sha256 is {actual}, not the expected {expected}")
        rep = npar.report(m5, native, args.rule)
    except (npar.ParityError, mt5_export.ExportError, OSError, ValueError) as error:
        print(f"maq-api factory native-parity: refused: {error}", file=sys.stderr)
        return 2
    if args.out:
        Path(args.out).write_text(json.dumps(rep, sort_keys=True, indent=1) + "\n")
    print(json.dumps(npar.summary(rep), sort_keys=True, indent=1))
    return 0 if rep["verdict"] == "PASS" else 1


def _market_research(session: Any, args: argparse.Namespace, data: bytes) -> dict[str, Any]:
    """Build the snapshot from the export on stdin and the recorded inputs; record it with --execute."""
    from pathlib import Path

    from maq_api.db.models import FactoryDataset, FactoryStrategyVersion
    from maq_api.factory import evidence, mt5_export
    from maq_api.factory import market_research as mr

    if not args.server:
        raise evidence.EvidenceError("--server is required")
    tpl = session.get(FactoryStrategyVersion, args.version)
    if tpl is None:
        raise evidence.EvidenceError("--version is not a registered strategy version")
    export = mt5_export.parse(data)
    dataset = session.get(FactoryDataset, export.sha256)
    if dataset is None or evidence.dataset_server(dataset) != args.server:
        raise evidence.EvidenceError("the export on stdin is not a registered dataset of --server")
    # v03.4.7 (SF-MTF): the snapshot's bars are the template's timeframe; M15/H1 are derived from the M5
    # export AFTER the M5 split (build_aggregated, techi-market-research/2); M5 keeps format 1 unless asked
    timeframe = args.timeframe or tpl.timeframe
    if timeframe != tpl.timeframe:
        raise evidence.EvidenceError(
            f"--timeframe {timeframe} is not the template's timeframe {tpl.timeframe}"
        )
    if timeframe not in ("M5", "M15", "H1"):
        raise evidence.EvidenceError(
            f"no market research for {timeframe} templates (M5, M15 or H1)"
        )
    fmt = args.research_format or (1 if timeframe == "M5" else 2)
    if timeframe != "M5" and fmt != 2:
        raise evidence.EvidenceError("a derived (M15/H1) snapshot is techi-market-research/2 only")
    inputs = mr.gather(session, template_version_id=tpl.id, server=args.server, program=tpl.strategy_id,
                       include_family=fmt == 2)  # fmt: skip
    common: dict[str, Any] = {"server": args.server, "template_version_id": tpl.id, "spec": inputs["spec"],
                              "profile_row": inputs["profile_row"], "broker_costs_row": inputs["broker_costs_row"],
                              "trials": inputs["trials"]}  # fmt: skip
    if timeframe == "M5":
        snapshot = mr.build(export, inputs["rule"], research_format=fmt, **common)
    else:
        snapshot = mr.build_aggregated(export, inputs["rule"], timeframe, **common)
    digest = mr.sha256(snapshot)
    if args.out:
        Path(args.out).write_text(json.dumps(snapshot, sort_keys=True, indent=1))
    out: dict[str, Any] = {"snapshot_sha256": digest, "format": snapshot["format"], "timeframe": timeframe,
                           "derived": mr.derived(snapshot),
                           "bytes": len(json.dumps(snapshot, sort_keys=True, separators=(",", ":"))),
                           "window": snapshot["window"], "source": snapshot["source"],
                           "research_context": mr.research_context(snapshot), "dry_run": not args.execute,
                           "already_recorded": mr.find(session, digest) is not None}  # fmt: skip
    if args.execute:
        row = mr.record(session, snapshot, template_version_id=tpl.id, operator=args.operator)
        out.update({"row": row.id, "row_hash": row.row_hash})
    return out


def _factory_campaign(args: argparse.Namespace, settings: ApiSettings) -> int:
    """Phase B research campaigns, host only. ``generate`` makes ONE paid AI call, only with the
    server ceiling, the panel switch, an enabled Claude account and --confirm-paid-call."""
    from maq_api.db.session import Database
    from maq_api.factory import campaign as campaigns
    from maq_api.factory import generator

    if not args.campaign and args.action not in ("campaign-create", "campaign-preview"):
        print(f"maq-api factory {args.action}: --campaign is required", file=sys.stderr)
        return 2
    database = Database(settings.database_url)
    try:
        if args.action == "generate":
            if not args.confirm_paid_call:
                print(
                    "maq-api factory generate: refused: add --confirm-paid-call (one paid call)",
                    file=sys.stderr,
                )
                return 2
            complete = _generation_completion(database, settings, args.campaign)
            result: Any = generator.generate(
                database.session, args.campaign, complete, args.operator
            )
        else:
            with database.session() as session:
                if args.action == "campaign-preview":
                    # v03.4.9: a pre-registration (stdin) created and previewed INSIDE a transaction that is
                    # always rolled back: nothing is recorded, reserved or sent (no provider is contacted).
                    # The shas hold for the database as it is now (prior runs, recorded evidence).
                    raw = sys.stdin.buffer.read()
                    row = campaigns.create(session, raw, args.operator, preview=True)
                    try:
                        result = generator.preview(session, row)
                        result["preregistration_sha256"] = row.preregistration_sha256
                        result["model_profile"] = row.preregistration.get("model_profile")
                        result["budget"] = row.preregistration["budget"]
                        result["dsr_accounting"] = row.preregistration.get("dsr_accounting")
                        result["prior_runs_at_creation"] = row.preregistration[
                            "prior_runs_at_creation"
                        ]
                        # v03.4.9: a budget above the default caps needs the operator's approval at creation
                        result["budget_approval_required"] = campaigns.budget_approval(
                            campaigns.Preregistration.model_validate_json(raw)
                        )
                        result["recorded"] = False
                    finally:
                        session.rollback()
                    result = _preview_out(args, result)
                elif args.action == "campaign-create":
                    row = campaigns.create(session, sys.stdin.buffer.read(), args.operator,
                                           approved_budget_usd=args.approve_budget_usd)  # fmt: skip
                    result = {"campaign": row.name, "id": row.id, "preregistration_sha256": row.preregistration_sha256,
                              "prior_runs_at_creation": row.preregistration["prior_runs_at_creation"]}  # fmt: skip
                    if row.preregistration.get("dsr_accounting"):  # v03.4.7: cumulative family N
                        result["dsr_accounting"] = row.preregistration["dsr_accounting"]
                    if row.preregistration.get("generator"):
                        result["generator"] = row.preregistration["generator"]
                    if row.preregistration.get(
                        "model_profile"
                    ):  # v03.4.9 (earlier outputs unchanged)
                        result["model"] = row.preregistration["model"]
                        result["effort"] = row.preregistration.get("effort")
                        result["budget"] = row.preregistration["budget"]
                else:
                    camp = campaigns.get(session, args.campaign)
                    from maq_api.factory import campaign_results as cr

                    if args.action == "generate-preview":
                        # v03.4.7: the exact provider request of the next call, built by reserve() and rolled
                        # back: nothing is reserved, recorded or sent (no provider is contacted)
                        result = generator.preview(session, camp)
                        session.rollback()
                        result = _preview_out(args, result)
                    elif args.action == "campaign-snapshot":
                        result = cr.take_snapshot(
                            session, camp.name, args.engine_commit or "", args.operator
                        )
                        result["dry_run"] = not args.execute
                        if not args.execute:
                            session.rollback()
                    elif args.action == "campaign-snapshot-show":
                        result = cr.snapshot_of(session, camp.name)
                    elif args.action == "record-campaign":
                        if not args.bundle_sha256:
                            raise campaigns.CampaignError("--bundle-sha256 is required")
                        result = cr.record_campaign(session, camp.name, sys.stdin.buffer.read(),
                                                    expected_sha256=args.bundle_sha256, source=args.source,
                                                    actor=args.operator)  # fmt: skip
                        result["dry_run"] = not args.execute
                        if not args.execute:
                            session.rollback()
                    elif args.action == "generator-change":
                        result = generator.record_generator_change(
                            session, camp, args.reason or "", args.operator
                        )
                        result["dry_run"] = not args.execute
                        if not args.execute:
                            session.rollback()
                    elif args.action == "register-candidates":
                        from maq_api.factory import dynamic_registry

                        result = dynamic_registry.register_campaign(
                            session, camp.name, args.operator
                        )
                    elif args.action == "campaign-freeze":
                        event = campaigns.freeze(session, camp, args.operator)
                        result = {"campaign": camp.name, "frozen": event.details["candidates"]}
                    else:
                        result = {"campaign": camp.name, "preregistration_sha256": camp.preregistration_sha256,
                                  "budget": campaigns.budget_state(session, camp),
                                  "accounting": campaigns.program_accounting(session, camp.program),
                                  "dsr_accounting": cr.dsr_accounting(session, camp.program)}  # fmt: skip
    except (campaigns.CampaignError, generator.GenerationError, ValueError) as error:
        print(f"maq-api factory {args.action}: refused: {error}", file=sys.stderr)
        return 2
    finally:
        database.dispose()
    print(json.dumps(result, sort_keys=True, default=str, indent=1))
    return 0


def _preview_out(args: argparse.Namespace, result: dict[str, Any]) -> dict[str, Any]:
    """Write the previewed request (``--out``: indented JSON; ``--out-canonical``: the exact canonical bytes
    whose sha256 is ``request_sha256``) and drop it from the printed result when written."""
    from pathlib import Path

    from maq_api.factory import generator

    if args.out:
        Path(args.out).write_text(json.dumps(result["request"], sort_keys=True, indent=1))
    if getattr(args, "out_canonical", None):
        Path(args.out_canonical).write_bytes(generator.canonical_request(result["request"]))
    if args.out or getattr(args, "out_canonical", None):
        result = {k: v for k, v in result.items() if k != "request"}
    return result


def _generation_completion(database: Any, settings: ApiSettings, campaign_name: str) -> Any:
    """The existing provider abstraction for the campaign's model, behind every paid-call gate
    (``research.campaigns.paid_completion``, shared with the research campaign AI step)."""
    from maq_api.research import campaigns

    return campaigns.paid_completion(database, settings, campaign_name)


def _state(args: argparse.Namespace, _settings: ApiSettings) -> int:
    from pathlib import Path

    from maq_api.state_snapshot import SnapshotError, snapshot

    # Never derived from other settings: on a workstation that would be the project root.
    raw = args.state_dir or os.environ.get("MAQ_STATE_DIR")
    if not raw:
        print("maq-api state snapshot: --state-dir or MAQ_STATE_DIR is required", file=sys.stderr)
        return 2
    state_dir = Path(raw)
    try:
        result = snapshot(state_dir, Path(args.out))
    except SnapshotError as error:
        print(f"maq-api state snapshot: refused: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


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
    # R5-B2: behind the proxy there is no silent SQLite default.
    if not settings.database_url_configured:
        reasons.append("MAQ_API_DATABASE_URL(_FILE) must be set (no SQLite fallback "
                       "behind the proxy)")  # fmt: skip
    elif settings.database_kind != "postgresql":
        reasons.append(f"the database must be PostgreSQL behind the proxy "
                       f"(got {settings.database_kind})")  # fmt: skip
    if sys.platform == "win32":
        reasons.append("the KEK file mode cannot be checked on Windows (ADR-0015 §10)")
    reasons.extend(_public_admin_networks(settings.admin_networks))
    from maq_api.auth_readiness import auth_ready

    ready, why = auth_ready(settings)
    if not ready:
        reasons.append(why)
    return reasons


def _public_admin_networks(networks: Sequence[str]) -> list[str]:
    """Behind the proxy, enrolment networks must be private (ZeroTier members since D-54;
    D-44): never
    ``/0`` and never a range that contains a public address (R3 A-3)."""
    import ipaddress

    reasons = []
    for value in networks:
        network = ipaddress.ip_network(value, strict=False)  # validated by ApiSettings
        if network.prefixlen == 0 or not (network.is_private or network.is_loopback):
            reasons.append(f"MAQ_API_ADMIN_NETWORKS: {value} is not a private network; "
                           "enrolment must come from the admin VPN")  # fmt: skip
    return reasons


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


def _db_downgrade(args: argparse.Namespace, settings: ApiSettings) -> int:
    """Return the schema to an older revision before an image rollback (PHASE_3_4_BINANCE_PLAN §4)."""
    from maq_api.db.session import Database

    if not args.to_revision:
        print("db downgrade needs --to <revision>", file=sys.stderr)
        return 2
    database = Database(settings.database_url, connect_timeout=settings.db_connect_timeout)
    try:
        before = database.current_revision()
        database.downgrade(args.to_revision)
        print(f"revision: {database.current_revision()} (was {before})")
        return 0
    except ValueError as error:
        print(f"db downgrade refused: {error}", file=sys.stderr)
        return 2
    finally:
        database.dispose()


def _a7(args: argparse.Namespace) -> int:
    """A7 offline tools; refused data (hold-out, no authorization) exit 3 (BLOCKED)."""
    import json as _json

    from maq_api.intelligence import prompts_v2, shadow
    from maq_api.intelligence.counterfactual import DataGateClosed

    if args.action == "scorecard-protocol":
        from maq_api.intelligence import scorecard, scorecard_live

        report: dict[str, Any] = {"protocol": scorecard.PROTOCOL, "protocol_sha256": scorecard.protocol_sha256(),
                                  "od07_decision": scorecard_live.OD07_DECISION, "od07_scope": scorecard_live.SCOPE}  # fmt: skip
    elif args.action == "prompts":
        report = {
            "prompt_set": prompts_v2.PROMPT_SET, "fingerprint": prompts_v2.fingerprint(),
            "live": False, "roles": {r: {"system_prompt": prompts_v2.system_prompt(r),
                                         "schema": prompts_v2.output_schema(r)}
                                     for r in prompts_v2.ROLES},
        }  # fmt: skip
    else:
        if args.input is None:
            print("maq-api a7: --input is required", file=sys.stderr)
            return 2
        dataset = _json.loads(args.input.read_text(encoding="utf-8"))
        try:
            if args.action == "counterfactual":
                report = shadow.counterfactual_batch(dataset)
            elif args.action == "scorecard":
                from maq_api.intelligence import scorecard

                report = {**scorecard.evaluate(scorecard.from_dataset(dataset), replay=_scorecard_replay(args)), "data": {
                    k: dataset.get(k) for k in ("source", "authorization_ref", "instrument")}}  # fmt: skip
            elif args.action == "experiment-plan":
                from maq_api.intelligence import experiment

                if args.per_call is None:
                    print("maq-api a7: --per-call is required", file=sys.stderr)
                    return 2
                per_call = _json.loads(args.per_call.read_text(encoding="utf-8"))
                report = experiment.plan(dataset, per_call)
            else:
                from maq_core.paths import project_root

                root = str(project_root(dict(os.environ)))
                config = args.fusion_config or Path(root) / "config" / "fusion_config.yaml"
                fuse, sha = shadow.live_fusion(root, str(config))
                report = shadow.shadow_compare(dataset, fuse, fusion_sha256=sha)
        except DataGateClosed as error:
            print(f"maq-api a7: BLOCKED: {error}", file=sys.stderr)
            return 3
    text = _json.dumps(report, indent=2, sort_keys=True, default=str)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


_A7_DB = frozenset({"record-experiment", "scorecard-status", "scorecard-register", "scorecard-update", "scorecard-report"})


def _scorecard_replay(args: argparse.Namespace) -> Any:
    """The fusion rules a run recorded, from the files at hand: ``--fusion-config`` is one file or a directory of them.
    None for rules whose file is not there. A dataset without recorded rules gets the first file with five agents."""
    import hashlib

    from maq_api.intelligence.scorecard import AGENTS
    from maq_api.services.ai_profiles import merged_fusion
    from maq_api.services.analysis import FIVE_AGENT_EPOCH, legacy, with_extra_agents
    from maq_core.paths import project_root

    root = str(project_root(dict(os.environ)))
    path = Path(args.fusion_config or Path(root) / "config" / "fusion_config.yaml")
    files = sorted(path.glob("*.yaml")) if path.is_dir() else [path]
    if not files:
        raise OSError(f"no fusion configuration in {path}")
    load = legacy("tools.config_loader", root).load_yaml
    known = {hashlib.sha256(f.read_bytes()).hexdigest(): load(f) for f in files}
    engine = legacy("fusion.fusion_engine", root)
    made: dict[str, Any] = {}

    def build(rules: Mapping[str, Any]) -> Any:
        extra = list(rules.get("extra_agents") or []) if rules else ["nvidia"]
        epoch = rules.get("decision_epoch") or FIVE_AGENT_EPOCH
        for sha, config in known.items():  # analysis: the sha of a run with extra agents covers them and their epoch
            own = hashlib.sha256(f"{sha}+{','.join(extra)}+{epoch}".encode()).hexdigest() if extra else sha
            if not rules or rules.get("fusion_config_sha256") == own:
                patch = rules.get("fusion_patch")
                full = with_extra_agents(merged_fusion(config, patch) if patch else config, extra)
                if not set(full.get("models") or []) <= set(AGENTS):  # a voter this scorecard does not know
                    return None

                def fuse(signals: list[dict[str, Any]], full: dict[str, Any] = full) -> str:
                    action = engine.fuse_signals(signals, full).get("action")
                    return action if action in ("BUY", "SELL") else "HOLD"

                return fuse
        return None

    def replay(rules: Mapping[str, Any]) -> Any:
        key = json.dumps(rules, sort_keys=True, default=str)
        if key not in made:
            made[key] = build(rules)
        return made[key]

    return replay


def _a7_scorecard(args: argparse.Namespace, settings: ApiSettings) -> int:
    """Host only. ``status`` shows no result; ``register``, ``update`` and ``report`` exit 3 (BLOCKED) while OD-07 is open."""
    from datetime import UTC, datetime

    from maq_api.db.session import Database
    from maq_api.intelligence import scorecard_display as display
    from maq_api.intelligence import scorecard_live as live
    from maq_api.services.config_versions import VersionError

    if args.action in ("scorecard-register", "scorecard-update") and not args.operator:
        print(f"maq-api a7 {args.action}: --operator is required", file=sys.stderr)
        return 2
    replay = None
    if args.action == "scorecard-status" or live.OD07_DECISION is not None:
        try:
            replay = _scorecard_replay(args)
        except OSError as error:
            if args.action != "scorecard-status":  # never a report without them by accident
                print(f"maq-api a7: the fusion rules cannot be read: {error}", file=sys.stderr)
                return 2
    now = datetime.now(UTC)
    try:
        with Database(settings.database_url).session() as session:
            if args.action == "scorecard-status":
                report = live.status(session, now, settings.snapshot_retention, replay)
            elif args.action == "scorecard-register":
                report = live.register(session, args.operator, now, settings.snapshot_retention, replay)
            elif args.action == "scorecard-update":
                try:
                    report = display.still_missing(session, live.update(session, args.operator, now, replay))
                except live.ScorecardClosed:
                    if args.display:  # the page must say so, never show the earlier file as if all were well
                        closed = {"recorded": [], "failed": [{"session": "all", "error": "ScorecardClosed"}]}
                        display.write(args.display, display.build(session, now, settings.snapshot_retention, replay, closed, None))
                    raise
                if args.display:
                    display.write(args.display, display.build(session, now, settings.snapshot_retention, replay, report,
                                                              display.read(args.display)))  # fmt: skip
            else:
                report = live.report(session, replay)
    except live.ScorecardClosed as error:
        print(f"maq-api a7: BLOCKED: {error}", file=sys.stderr)
        return 3
    except VersionError as error:
        print(f"maq-api a7: REFUSED: {error.message}", file=sys.stderr)
        return 2
    text = live.as_text(report)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    if args.action == "scorecard-update" and report["failed"]:
        print(f"maq-api a7: {len(report['failed'])} session(s) could not be recorded; the others are", file=sys.stderr)
        return 1
    return 0


def _research_acquire(args: argparse.Namespace) -> int:
    """A6 acquisition (no DB, no secrets): plan + storage estimate (dry run) or a resumable, limited download."""
    from maq_api.research.acquisition import downloader as dl
    from maq_api.research.acquisition import sources as src

    store_dir = args.store or (
        Path(v) if (v := os.environ.get("MAQ_RESEARCH_ACQUISITION_DIR")) else None
    )
    if store_dir is None:
        print(
            "maq-api research-data: --store or MAQ_RESEARCH_ACQUISITION_DIR is required",
            file=sys.stderr,
        )
        return 2
    if args.action == "acquisition-status":
        print(json.dumps(dl.status(store_dir.resolve()), indent=2, default=str))
        return 0
    if not args.month_from or not args.month_to:
        print("maq-api research-data acquire: --from and --to are required", file=sys.stderr)
        return 2
    try:
        plan = dl.plan(args.feed, args.symbol, args.month_from, args.month_to)
        store = dl.Store(store_dir.resolve())
        if args.reverify:  # offline: the stored originals only
            print(json.dumps(dl.reverify(plan, store), indent=2, default=str))
            return 0
        limits = dl.Limits(limit=max(1, args.limit), max_store_bytes=int(args.max_store_gb * 1024**3),
                           min_free_bytes=int(args.min_free_gb * 1024**3))  # fmt: skip
        if not args.execute:
            print(json.dumps({"dry_run": True, "source": plan.source, "symbol": plan.symbol,
                              "partitions": plan.partitions, "limit_per_run": args.limit,
                              "estimate": dl.estimate(store.partitions(), len(plan.partitions)),
                              "preflight": dl.preflight(plan, store, limits),
                              "licence": src.LICENCES.get(plan.source),
                              "source_evaluation": src.SOURCES[plan.source]}, indent=2, default=str))  # fmt: skip
            return 0
        src.require_download_licence(plan.source)  # AD-03 / AD-06: no real download without resolved usage rights
        result = dl.run(plan, store, src.urllib_transport(), limits)
    except (dl.AcquisitionRefused, src.SourceError) as error:
        print(f"maq-api research-data: REFUSED {error.code}: {error}", file=sys.stderr)
        return 3
    print(json.dumps(result, indent=2, default=str))
    return 0 if not result["stopped"] else 4


def _research_data(args: argparse.Namespace, settings: ApiSettings | None) -> int:
    """A6 host command: a dataset manifest (inspect) or its immutable registration (register --execute)."""
    from maq_api.research import datasets

    if args.file is None:
        print("maq-api research-data: --file is required", file=sys.stderr)
        return 2
    try:
        datasets.guard_filename(args.file.name)
        data = args.file.read_bytes()
        # the worker and the trial count read the label from the file itself: a synthetic file that does not say so would count
        if "synthetic" in args.source.lower() and datasets.header(data).get("source") != "synthetic":  # fmt: skip
            raise datasets.DatasetRefused("synthetic_not_declared", "the file's own header must say # source=synthetic")  # fmt: skip
        exposure: list[dict[str, Any]] = []
        database = None
        if settings is not None:
            from maq_api.db.session import Database
            from maq_api.services import research_datasets

            database = Database(settings.database_url)
            with database.session() as session:
                exposure = research_datasets.exposure(session)
        manifest = datasets.build(data, source=args.source, provenance=args.provenance,
                                  timezone_rule=args.timezone_rule, exposure=exposure)  # fmt: skip
    except datasets.DatasetRefused as error:
        print(f"maq-api research-data: REFUSED {error.code}: {error}", file=sys.stderr)
        return 3
    summary = {
        k: manifest[k]
        for k in ("sha256", "symbol", "timeframe", "rows", "interval_server", "quality")
    }
    summary["years"] = manifest["coverage"]["years"]
    summary["time"] = manifest["time"]["status"]
    summary["classification"] = manifest["classification"]["proposed_class"]
    if args.action == "inspect" or not args.execute:
        print(json.dumps({"dry_run": args.action == "register", **summary}, indent=2, default=str))
        return 0
    if not args.operator or database is None:
        print("maq-api research-data register --execute: --operator is required", file=sys.stderr)
        return 2
    from sqlalchemy import select

    from maq_api.db.models import Operator
    from maq_api.services import research_datasets
    from maq_api.services.config_versions import VersionError

    try:
        with database.session() as session:
            actor = session.scalar(select(Operator.id).where(Operator.username == args.operator))
            row = research_datasets.register(session, str(actor), manifest)
            if settings is not None and settings.research_evidence_dir:
                from maq_api.research.importer import EvidenceStore

                row["stored"] = EvidenceStore(Path(settings.research_evidence_dir)).put(
                    "datasets", data
                )
    except VersionError as error:
        print(f"maq-api research-data: REFUSED: {error.message}", file=sys.stderr)
        return 2
    print(json.dumps(row, indent=2, default=str))
    return 0


def _research_features(args: argparse.Namespace, settings: ApiSettings | None) -> int:
    """Market Intelligence host command: a ``techi-feature-file/1`` header (feature-inspect, no DB) or its immutable
    registration (feature-register: dry run unless ``--execute --operator``). ``--file -`` reads standard input (the
    api container's root filesystem is read only). Refused (exit 3): a protected or non-D span, tampered rows, a
    missing instrument or another feature definition."""
    from maq_api.features import featurefile
    from maq_api.services import research_feature_datasets as rfd

    if args.file is None:
        print("maq-api research-data: --file is required", file=sys.stderr)
        return 2
    data = sys.stdin.buffer.read() if str(args.file) == "-" else args.file.read_bytes()
    try:
        content = rfd.inspect(data)
    except (featurefile.FeatureFileError, ValueError) as error:
        print(f"maq-api research-data: REFUSED {getattr(error, 'code', 'invalid_feature_dataset')}: {error}",
              file=sys.stderr)  # fmt: skip
        return 3
    summary = {k: content[k] for k in ("sha256", "bytes", "feature_set", "proxy_format", "spans", "rows")}
    if args.action == "feature-inspect" or not args.execute or settings is None:
        print(json.dumps({"dry_run": args.action == "feature-register", **summary}, indent=2, default=str))
        return 0
    if not args.operator:
        print("maq-api research-data feature-register --execute: --operator is required", file=sys.stderr)
        return 2
    from sqlalchemy import select

    from maq_api.db.models import Operator
    from maq_api.db.session import Database
    from maq_api.services.config_versions import VersionError

    try:
        with Database(settings.database_url).session() as session:
            actor = session.scalar(select(Operator.id).where(Operator.username == args.operator))
            if actor is None:
                print("maq-api research-data: unknown operator", file=sys.stderr)
                return 2
            row = rfd.register(session, str(actor), content)
            if settings.research_evidence_dir:
                from maq_api.research.importer import EvidenceStore

                row["stored"] = EvidenceStore(Path(settings.research_evidence_dir)).put("datasets", data)
    except VersionError as error:
        print(f"maq-api research-data: REFUSED: {error.message}", file=sys.stderr)
        return 2
    print(json.dumps({**row, **summary}, indent=2, default=str))
    return 0


def _research_financing(args: argparse.Namespace, settings: ApiSettings | None) -> int:
    """H7 host command: the techi-symbol-spec/1 of a captured specification and its techi-financing-model/2 (inspect,
    no DB), or a NEW techi-cost-profile/3 = a registered profile + the financing model + its swap components + the
    swap_stress scenario (build-profile: dry run; --execute registers it under a new key only with the operator's
    approval of the exact content sha256). The source profile is never changed; exit 3 = refused."""
    from maq_api.services import research_financing as fin

    try:
        if args.action == "build-profile" and args.dataset:
            spec = None  # read from the registered dataset below
        else:
            try:  # a real stdin: unbuffered, never past the header; a test's in-memory stdin has no descriptor
                lines: Any = fin.unbuffered_lines(sys.stdin.fileno())
            except (AttributeError, OSError, ValueError):
                lines = sys.stdin.buffer
            header, raw = fin.read_header(lines)
            spec = fin.spec_from_header(header, raw)
        if spec is not None and args.action == "inspect":
            problems = fin.spec_problems(spec)
            out = {"spec": spec, "spec_sha256": fin.sha256(spec), "problems": problems,
                   "financing": fin.model(spec) if not problems else None}  # fmt: skip
            print(json.dumps(out, indent=2, default=str))
            return 0 if not problems else 3
    except fin.FinancingError as error:
        print(f"maq-api research-financing: REFUSED {error.code}: {error}", file=sys.stderr)
        return 3
    if settings is None or not args.profile:
        print("maq-api research-financing build-profile: --profile is required", file=sys.stderr)
        return 2
    from sqlalchemy import select

    from maq_api.db.models import Operator
    from maq_api.db.session import Database
    from maq_api.services import config_versions as cv
    from maq_api.services import research_costs, research_datasets

    database = Database(settings.database_url)
    try:
        with database.session() as session:
            docs = {d["key"]: d for d in cv.documents(session, research_costs.KIND)}
            if args.profile not in docs:
                print(f"maq-api research-financing: no cost profile {args.profile}", file=sys.stderr)
                return 2
            source = cv.get_version(session, research_costs.KIND, args.profile, docs[args.profile]["latest_version"])
            if spec is None:
                found = {d["key"]: d for d in cv.documents(session, research_datasets.KIND)}.get(args.dataset)
                if found is None:
                    print(f"maq-api research-financing: no research dataset {args.dataset}", file=sys.stderr)
                    return 2
                manifest = cv.get_version(session, research_datasets.KIND, args.dataset,
                                          found["latest_version"]).content  # fmt: skip
                spec = fin.spec_from_manifest(manifest, key=args.dataset)
            block = fin.model(spec)
            name = args.name or f"{source.content.get('name')} + financing"[:80]
            body = fin.with_financing(source.content, block, name=name)
            content = {**body, "format": research_costs.FORMAT}
            research_costs._validate(content, session)  # the register's own validation, before any approval
            digest = cv.sha256(content)
            if not args.execute:
                print(json.dumps({"dry_run": True, "source_profile": {"key": args.profile, "version": source.version},
                                  "sha256": digest, "content": content}, indent=2, default=str))  # fmt: skip
                return 0
            if args.approve_sha256 != digest or not args.operator:
                print(f"maq-api research-financing: the operator approves the exact content: --operator NAME "
                      f"--approve-sha256 {digest}", file=sys.stderr)  # fmt: skip
                return 2
            actor = session.scalar(select(Operator.id).where(Operator.username == args.operator))
            if actor is None:
                print(f"maq-api research-financing: unknown operator {args.operator}", file=sys.stderr)
                return 2
            row = research_costs.create(session, str(actor), body)
    except fin.FinancingError as error:
        print(f"maq-api research-financing: REFUSED {error.code}: {error}", file=sys.stderr)
        return 3
    except cv.VersionError as error:
        print(f"maq-api research-financing: REFUSED: {error.message}", file=sys.stderr)
        return 3
    finally:
        database.dispose()
    print(json.dumps(row, indent=2, default=str))
    return 0


def _a7_record(args: argparse.Namespace, settings: ApiSettings) -> int:
    """Host only: store an A7 evaluation report (metrics only) as an audited, immutable document."""
    from maq_api.db.session import Database
    from maq_api.services import a7_experiments
    from maq_api.services.config_versions import VersionError

    if args.input is None or not args.key or not args.operator:
        print(
            "maq-api a7 record-experiment: --input, --key and --operator are required",
            file=sys.stderr,
        )
        return 2
    report = json.loads(args.input.read_text(encoding="utf-8"))
    database = Database(settings.database_url)
    try:
        with database.session() as session:
            row = a7_experiments.record(session, args.operator, args.key, report)
    except VersionError as error:
        print(f"maq-api a7: REFUSED: {error.message}", file=sys.stderr)
        return 2
    print(json.dumps(row, indent=2))
    return 0


def _research_native(args: argparse.Namespace) -> int:
    """H8: capability / plan / compare of the native MT5 chain. Nothing runs Windows or MT5; exit 3 = BLOCKED."""
    from datetime import date

    from maq_api.research import native
    from maq_api.research import windows_package as wp

    def load(path: Path | None, option: str) -> Any:
        if path is None:
            raise SystemExit(f"maq-api research native {args.action}: {option} is required")
        return json.loads(path.read_text(encoding="utf-8"))

    if args.action == "compare":
        report = native.compare(load(args.python, "--python"), load(args.native, "--native"))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["verdict"] != "not_comparable" else 3
    if args.action == "executor":
        from maq_api.research import ex5_allowlist
        from maq_api.research import native_interpreter as interp

        state = ex5_allowlist.executor_state(args.allowlist, interp.EX5_NAME)
        print(json.dumps({"executor": interp.EX5_NAME, "registered_state": native.SPEC_INTERPRETER.state,
                          "allowlist_state": state, "features": list(interp.FEATURES),
                          "unsupported_codes": list(interp.UNSUPPORTED_CODES),
                          "source": interp.source_manifest()}, indent=2, sort_keys=True))  # fmt: skip
        return 0
    spec = load(args.spec_file, "--spec-file")
    cap = native.capability_report(spec, version_id=args.version_id)
    if args.action == "capability":
        print(json.dumps(cap, indent=2, sort_keys=True))
        return 0
    missing = [n for n, v in (("--ex5-sha256", args.ex5_sha256), ("--package-id", args.package_id),
                              ("--from", args.nfrom), ("--to", args.nto), ("--out", args.out)) if not v]  # fmt: skip
    if missing:
        print(f"maq-api research native plan: {', '.join(missing)} required", file=sys.stderr)
        return 2
    executor = next((e for e in native.NATIVE_EXECUTORS.values() if e.accepted and e.ex5_sha256 == args.ex5_sha256),
                    None)  # fmt: skip
    if executor is None or not cap["native_package"]:
        reasons = cap["reasons"] if not cap["native_package"] else []
        if executor is None:
            reasons = [*reasons, "BLOCKED: no ACCEPTED research executor for this EX5 (TechiSpecResearchEA is "
                       "registered, its EX5 is pending Windows compile and acceptance)"]  # fmt: skip
        print(json.dumps({"status": "BLOCKED", "capability": cap, "reasons": reasons}, indent=2, sort_keys=True))
        return 3
    if args.ex5_file is None:
        print("maq-api research native plan: --ex5-file is required", file=sys.stderr)
        return 2
    from maq_api.research import spans

    d = next(x for x in spans.SPANS if x.id == "xauusd-factory-is")
    from maq_api.research import ex5_allowlist

    run_inputs = ({"InpTimezoneRule": args.timezone_rule or "", "InpSizingCommissionPerLot": args.sizing_commission_per_lot,
                   "InpSessionClock": args.session_clock, "InpSessionCloseMinute": args.session_close_minute,
                   "InpSessionOpenMinute": args.session_open_minute, "InpSessionSourceSha256": args.session_source_sha256}
                  if executor.run_inputs else {})  # fmt: skip
    try:
        allow = native.load_allowlist(args.allowlist)
        package, record = native.plan(
            spec, version_id=cap["version_id"], executor=executor, allowlist=allow, package_id=args.package_id,
            symbol=args.symbol, period=args.period, d_window=(d.start.date(), (d.end or d.start).date()),
            from_date=date.fromisoformat(args.nfrom), to_date=date.fromisoformat(args.nto),
            run_inputs=run_inputs)  # fmt: skip
        ex5 = args.ex5_file.read_bytes()
        package_allow = ex5_allowlist.research_package_hashes(args.allowlist)
        data = wp.build_package(package, ex5, ex5_allowlist=package_allow,
                                data_files=native.package_files(spec, executor))  # fmt: skip
        wp.check_package(data, ex5_allowlist=package_allow)
    except (native.NativeError, wp.PackageError) as error:
        print(f"maq-api research native: REFUSED {error}", file=sys.stderr)
        return 3
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.package_id}.zip").write_bytes(data)
    (args.out / f"{args.package_id}.plan.json").write_text(json.dumps(record, indent=2, sort_keys=True))
    print(json.dumps(record, indent=2, sort_keys=True))
    return 0


# ---------------------------------------------------------------------------- WS-C (read-only, offline)
def _ws_c_command(argv: Sequence[str]) -> int | None:
    """WS-C: ``research-data profile`` (techi-dataset-profile/1) and ``research directional`` (techi-directional/1).
    Read-only and offline (no settings, no DB, no writes): None for any other command. Exit 0 ok, 2 usage, 3 refused."""
    words = list(argv)
    if words[:2] == ["research-data", "profile"]:
        parser = argparse.ArgumentParser(prog="maq-api research-data profile",
                                         description="techi-dataset-profile/1 of one dataset file (read-only; the "
                                                     "hold-out is refused from the header before any row is read)")  # fmt: skip
        parser.add_argument("--dataset-file", required=True,
                            help="a techi-mt5-export/1|2 or techi-thirdparty-bars/1 file, or - for stdin")  # fmt: skip
        parser.add_argument(
            "--timezone-rule", help="the server's VERIFIED D-SF-9 rule (MT5 exports)"
        )
        parser.add_argument("--source", help="where the file comes from (label only)")
        parser.add_argument("--json", action="store_true", help="the full profile as JSON")
    elif words[:2] == ["research", "directional"]:
        parser = argparse.ArgumentParser(prog="maq-api research directional",
                                         description="techi-directional/1: NON-GATING directional diagnostics of "
                                                     "evidence trades over the dataset bars (read-only)")  # fmt: skip
        parser.add_argument("--evidence", required=True, type=Path,
                            help="a techi-research-evidence/1 bundle, a research result JSON or a trades.csv")  # fmt: skip
        parser.add_argument(
            "--bars", required=True, help="the dataset file the evidence ran on, or - for stdin"
        )
        parser.add_argument(
            "--timezone-rule", help="the server's VERIFIED D-SF-9 rule (MT5 exports)"
        )
        parser.add_argument("--allow-other-bars", action="store_true",
                            help="accept bars whose sha256 differs from the evidence's dataset (recorded)")  # fmt: skip
        parser.add_argument("--json", action="store_true", help="the full diagnostics as JSON")
    else:
        return None
    args = parser.parse_args(words[2:])
    import io

    from maq_api.research import dataset_profile as dp
    from maq_api.research import datasets, directional

    def read_dataset(where: str) -> bytes:
        if where == "-":
            try:  # a real stdin: unbuffered, so no byte past the header is read before the guard
                fd = sys.stdin.fileno()
            except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
                return dp.read_guarded(sys.stdin.buffer.read)  # a test's in-memory stdin
            return dp.read_guarded(lambda n: os.read(fd, n))
        path = Path(where)
        datasets.guard_filename(path.name)
        with path.open("rb", buffering=0) as handle:
            return dp.read_guarded(handle.read)

    try:
        if words[0] == "research-data":
            report = dp.profile(read_dataset(args.dataset_file), timezone_rule=args.timezone_rule,
                                source=args.source)  # fmt: skip
            lines = dp.summary_lines(report)
        else:
            trades = directional.read_evidence(args.evidence.read_bytes())
            loaded = dp.load(read_dataset(args.bars), timezone_rule=args.timezone_rule)
            report = directional.diagnose(trades, loaded, allow_other_dataset=args.allow_other_bars)
            lines = directional.summary_lines(report)
    except (datasets.DatasetRefused, dp.ProfileRefused, directional.DirectionalRefused) as error:
        print(f"maq-api {' '.join(words[:2])}: REFUSED {error.code}: {error}", file=sys.stderr)
        return 3
    except OSError as error:
        print(f"maq-api {' '.join(words[:2])}: cannot read: {error}", file=sys.stderr)
        return 2
    print(
        json.dumps(report, indent=2, sort_keys=True, default=str) if args.json else "\n".join(lines)
    )
    return 0

"""``maq-gateway``: run the read-only gateway next to a MetaTrader 5 terminal (Windows).

Safety rules enforced at start-up (Phase 2):

* **Never public.** The gateway binds to loopback or to one *private* address
  (10/8, 172.16/12, 192.168/16, the 100.64/10 range Tailscale uses, IPv6 ULA).
  ``0.0.0.0``, ``::`` and public addresses are refused.
* **DEMO only.** After connecting, the account type must be DEMO; any other
  type stops the gateway with exit code 3.
* **No password over the wire.** ``MAQ_MT5_PASSWORD`` is only passed to the
  local terminal and is never served or logged; logs show a masked login.
* **Secrets from files (H2-F09).** ``MAQ_GATEWAY_TOKEN_FILE`` and
  ``MAQ_MT5_PASSWORD_FILE`` name files holding the secrets (fail closed, never an
  environment fallback; ``maq_mt5_gateway.secret_files``). ``--require-secret-files``
  (or ``MAQ_GATEWAY_REQUIRE_SECRET_FILES=1``) refuses secrets from the environment.
* **Encrypted transport (optional).** ``--ssl-certfile/--ssl-keyfile`` serve
  HTTPS; otherwise use a trusted tunnel (Tailscale, SSH) for remote access.
* Every write route answers 403 (``maq_core.safety``).
* **Account switching from the dashboard (ADR-0018 §5, optional).** ``MAQ_GATEWAY_ADMIN_TOKEN_FILE``
  names a separate admin token (never the read token). With it the gateway serves
  ``POST /admin/session`` (log in to a DEMO account; nothing else) and also starts when the
  terminal is not logged in yet: the api sends the active account. Without it the route
  does not exist.
* **Kill switch and execution policy (R5-H3-D).** ``--kill-switch-file`` names a
  file whose presence refuses every write (423). Without it, writes are refused
  as well. ``--execution-policy`` loads the gateway-local DEMO account and symbol
  allowlists and the maximum volume per order (JSON). Without it, every write is
  refused (``no_execution_policy``). Neither option lifts any lock.
* **DEMO server allowlist (v03.4.8, F-04).** ``--demo-servers`` (default
  ``$MAQ_MT5_DEMO_SERVERS``, else ``maq_core.demo_servers.DEFAULT_DEMO_SERVERS``) lists the exact
  DEMO trade server names the gateway may log into. ``--login`` needs ``--server`` on the list;
  otherwise the gateway refuses to start (exit 2) before the password reaches the terminal, and
  ``POST /admin/session`` refuses any other server before ``mt5.login``.
* **TECHI EA file bridge (v03.5.0, optional).** ``--ea-files-dir`` (the terminal's
  ``MQL5/Files/techi``) and ``--ea-state-dir`` enable ``POST /admin/ea/manifest|command|context``
  (admin token) and ``GET /ea/status``, ``GET /ea/ledger/{portfolio}`` (read token). The HMAC key
  comes only from ``MAQ_EA_HMAC_KEY_FILE``; without it every EA write answers 503. No order route.
* **Verified bootstrap (v03.4.8).** With ``--login``, the account the terminal reports after
  connecting must be exactly that login on ``--server`` (and DEMO). Otherwise the gateway refuses
  to start (exit 2) or, with the admin route, starts with the session ``degraded`` (nothing is
  served) until ``POST /admin/session`` verifies a DEMO account; the unverified bootstrap account
  is never used to restore a failed switch.
* **Server time.** ``--server-offset-hours`` is the trade server's zone minus UTC
  (MetaQuotes-Demo: 2 in winter, 3 in summer). ``auto`` infers it from live ticks
  of liquid symbols at start-up; when that is impossible (weekend, quiet market)
  the gateway starts with the known server's DST rule (``server_rule``) or 0
  (``auto_unverified``), and the dashboard flags quotes that arrive from the future. The offset is
  re-detected after every verified ``POST /admin/session`` and follows a known server's
  DST transitions while the session stays connected.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from maq_brokers.mt5 import Mt5Broker
    from maq_mt5_gateway.clock import ServerClock

TOKEN_ENV = "MAQ_GATEWAY_TOKEN"
KILL_SWITCH_ENV = "MAQ_GATEWAY_KILL_SWITCH_FILE"
TICK_SYMBOL_ENV = "MAQ_GATEWAY_TICK_SYMBOL"
POLICY_ENV = "MAQ_GATEWAY_EXECUTION_POLICY"
PASSWORD_ENV = "MAQ_MT5_PASSWORD"
ADMIN_TOKEN_ENV = "MAQ_GATEWAY_ADMIN_TOKEN"
REQUIRE_FILES_ENV = "MAQ_GATEWAY_REQUIRE_SECRET_FILES"
DEMO_SERVERS_ENV = "MAQ_MT5_DEMO_SERVERS"
EA_FILES_ENV = "MAQ_EA_FILES_DIR"
EA_STATE_ENV = "MAQ_EA_STATE_DIR"
CLOCK_DETECTION_TIMEOUT = 25  # within the admin route's 30-second recalibration budget
# Explicit allowlist (ipaddress.is_private also counts documentation and reserved ranges).
PRIVATE_NETWORKS = tuple(
    ipaddress.ip_network(net)
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)


def bind_problem(host: str) -> str | None:
    """Why ``host`` must not be used as a bind address, or None when it is acceptable."""
    if host in ("localhost",):
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return f"{host!r} is not an IP address; bind to 127.0.0.1 or one private interface address"
    if address.is_unspecified:
        return (
            f"{host} listens on every interface (including public ones); pick one private address"
        )
    if address.is_loopback:
        return None
    if any(address in net for net in PRIVATE_NETWORKS if net.version == address.version):
        return None
    return f"{host} is not a loopback or private address; the gateway must never be public"


def offset_hours(value: str) -> float | str:
    """``--server-offset-hours``: a number of hours (-14..14, half hours allowed) or ``auto``."""
    if value.strip().lower() == "auto":
        return "auto"
    try:
        hours = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("expected hours (e.g. 2 or 3) or 'auto'") from None
    if not -14 <= hours <= 14 or (hours * 2) != int(hours * 2):
        raise argparse.ArgumentTypeError("hours must be within -14..14 in half-hour steps")
    return hours


async def detect_offset(broker: Any, now: datetime | None = None,
                        applied_offset_hours: float = 0.0) -> tuple[float | None, str]:  # fmt: skip
    """Infer the trade server's offset from raw tick times. ``applied_offset_hours`` is the offset
    the broker subtracts now (added back, so a re-detection sees the raw server times)."""
    from maq_mt5_gateway.clock import CLOCK_SYMBOLS, estimate_offset

    try:
        names = await broker.available_symbols()
    except Exception:  # an older terminal: try the plain names
        names = list(CLOCK_SYMBOLS)
    raw = []
    for wanted in CLOCK_SYMBOLS:
        matches = sorted((n for n in names if n.upper().startswith(wanted)), key=len)
        if not matches:
            continue
        try:
            raw.append((await broker.tick(matches[0])).time + timedelta(hours=applied_offset_hours))
        except Exception:
            continue
    return estimate_offset(raw, now or datetime.now(UTC))


def apply_clock(broker: Mt5Broker, clock: ServerClock) -> None:
    """Before data are served (``auto`` only): a known clock change, and always the rule of the server the clock names now. A
    failed re-detection after a login must not leave the other server's rule behind."""
    offset = clock.advance_rule()
    if offset is not None:
        broker.set_server_time_offset(timedelta(hours=offset))
    broker.set_server_time_rule(clock.time_rule())


async def calibrate_clock(
    broker: Mt5Broker,
    clock: ServerClock,
    *,
    trigger: str,
    auto: bool,
    server: str | None,
    now: datetime | None = None,
) -> None:
    """Detect the offset from live ticks and apply it (``auto`` only; a manual offset is kept, but
    the verified server is recorded for ``/status``)."""
    if not auto:
        clock.set_server(server)
        broker.set_server_time_rule(None)  # the operator fixed one offset
        return
    now = now or clock.utc_clock.now()
    try:
        async with asyncio.timeout(CLOCK_DETECTION_TIMEOUT):
            current_offset = broker.server_time_offset.total_seconds() / 3600
            detected, why = await detect_offset(broker, now, current_offset)
    except TimeoutError:
        detected, why = None, "the terminal did not answer the clock probes in time"
    applied = clock.calibrate(detected, why, trigger=trigger, server=server, now=now)
    if applied is not None:
        broker.set_server_time_offset(timedelta(hours=applied))
    broker.set_server_time_rule(clock.time_rule())  # past times by the offset valid then, for a known server only
    if clock.source == "auto" and applied is not None:
        print(f"maq-gateway: trade server offset UTC{applied:+g} ({trigger}; {why})")
    elif applied is not None:
        print(f"WARNING: server offset UTC{applied:+g} ({trigger}; {clock.detail})",
              file=sys.stderr)  # fmt: skip
    else:
        print(f"WARNING: server offset not detected ({why}); keeping UTC"
              f"{clock.configured_offset_hours:+g} ({trigger}). Quotes from the future will be "
              "flagged; pass --server-offset-hours explicitly.", file=sys.stderr)  # fmt: skip


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="maq-gateway", description=__doc__.split("\n\n")[0])
    parser.add_argument("--terminal", help="path to terminal64.exe (default: auto-detect)")
    parser.add_argument(
        "--portable",
        action="store_true",
        help="the terminal runs with /portable (data inside its directory)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="loopback or one private address")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--login", type=int, help="account number (default: the logged-in one)")
    parser.add_argument("--server", help="trade server name, with --login")
    parser.add_argument(
        "--server-offset-hours",
        type=offset_hours,
        default=0.0,
        help="trade server time minus UTC (e.g. 2 or 3 for most FX brokers), or 'auto'",
    )
    parser.add_argument("--poll-interval", type=float, default=1.0, help="seconds between polls")
    parser.add_argument(
        "--tick-symbol",
        default=os.environ.get(TICK_SYMBOL_ENV, "XAUUSD"),
        help="the symbol of the live tick stream (read only; asleep until somebody listens); empty switches it off "
        f"(default: ${TICK_SYMBOL_ENV} or XAUUSD)",
    )
    parser.add_argument(
        "--mt5-timeout-ms",
        type=int,
        default=30_000,
        help="initialize() timeout; the first DEMO login under Wine took ~42 s",
    )
    parser.add_argument("--ssl-certfile", help="serve HTTPS with this certificate (PEM)")
    parser.add_argument("--ssl-keyfile", help="private key for --ssl-certfile (PEM)")
    parser.add_argument(
        "--kill-switch-file",
        default=os.environ.get(KILL_SWITCH_ENV) or None,
        help=f"a file whose presence refuses every write (default: ${KILL_SWITCH_ENV})",
    )
    parser.add_argument(
        "--execution-policy",
        default=os.environ.get(POLICY_ENV) or None,
        help=f"JSON: DEMO account and symbol allowlists, max volume (default: ${POLICY_ENV})",
    )
    parser.add_argument(
        "--demo-servers",
        default=os.environ.get(DEMO_SERVERS_ENV),
        help=f"comma-separated exact DEMO trade server names the gateway may log into "
        f"(default: ${DEMO_SERVERS_ENV}, else MetaQuotes-Demo,ICMarketsSC-Demo)",
    )
    parser.add_argument(
        "--ea-files-dir",
        default=os.environ.get(EA_FILES_ENV) or None,
        help="the terminal data dir's MQL5/Files/techi (TECHI EA file bridge; default: "
        f"${EA_FILES_ENV}); the HMAC key comes from MAQ_EA_HMAC_KEY_FILE",
    )
    parser.add_argument(
        "--ea-state-dir",
        default=os.environ.get(EA_STATE_ENV) or None,
        help=f"where the EA sequence numbers persist (default: ${EA_STATE_ENV})",
    )
    parser.add_argument(
        "--require-secret-files",
        action="store_true",
        default=os.environ.get(REQUIRE_FILES_ENV) == "1",
        help=f"refuse {TOKEN_ENV}/{PASSWORD_ENV} from the environment; use *_FILE "
        f"(default: ${REQUIRE_FILES_ENV}=1)",
    )
    return parser.parse_args(argv)


def load_policy(path: str) -> Any:
    """Read and validate the gateway-local execution policy (exits 2 on any problem)."""
    import json

    from maq_core.safety import ExecutionPolicy

    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("the policy must be a JSON object")
        return ExecutionPolicy.from_mapping(data)
    except (OSError, ValueError) as error:
        # The message names the problem, never the file's account values.
        raise SystemExit(f"Refusing to start: bad execution policy {path}: "
                         f"{type(error).__name__}: {str(error)[:200]}") from None  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    from maq_mt5_gateway.secret_files import SecretError, secret_setting

    try:
        token = secret_setting(TOKEN_ENV, require_files=args.require_secret_files) or ""
        password = secret_setting(PASSWORD_ENV, require_files=args.require_secret_files)
        admin_token = secret_setting(ADMIN_TOKEN_ENV, require_files=args.require_secret_files)
    except SecretError as error:
        print(f"Refusing to start: {error}.", file=sys.stderr)
        return 2
    if len(token) < 16:
        print(f"Set {TOKEN_ENV} (or {TOKEN_ENV}_FILE) to a random string of at least 16 "
              "characters.", file=sys.stderr)  # fmt: skip
        return 2
    if admin_token is not None and (len(admin_token) < 16 or admin_token == token):
        print(f"{ADMIN_TOKEN_ENV} must be at least 16 characters and differ from {TOKEN_ENV}.",
              file=sys.stderr)  # fmt: skip
        return 2
    if not 1_000 <= args.mt5_timeout_ms <= 600_000:
        print("--mt5-timeout-ms must be between 1000 and 600000.", file=sys.stderr)
        return 2
    problem = bind_problem(args.host)
    if problem:
        print(f"Refusing to start: {problem}.", file=sys.stderr)
        return 2
    if bool(args.ssl_certfile) != bool(args.ssl_keyfile):
        print("--ssl-certfile and --ssl-keyfile go together.", file=sys.stderr)
        return 2
    from maq_core.demo_servers import DemoServerError, is_allowed, parse_demo_servers

    try:
        demo_servers = parse_demo_servers(args.demo_servers)
    except DemoServerError as error:
        print(f"Refusing to start: {error}.", file=sys.stderr)
        return 2
    if args.login is not None and not is_allowed(args.server, demo_servers):
        # F-04: the bootstrap password reaches the terminal only for an allowlisted DEMO server
        print("Refusing to start: --login needs --server set to a DEMO server on the allowlist "
              f"({', '.join(sorted(demo_servers))}).", file=sys.stderr)  # fmt: skip
        return 2
    if args.execution_policy:
        from maq_core.safety import set_execution_policy

        try:
            set_execution_policy(load_policy(args.execution_policy))
        except SystemExit as stop:
            print(stop, file=sys.stderr)
            return 2

    import uvicorn

    from maq_brokers.base import BrokerConnectionError
    from maq_brokers.mt5 import Mt5Broker
    from maq_mt5_gateway.app import GatewayKillSwitch, _same, create_app, mask_login
    from maq_mt5_gateway.clock import ServerClock
    from maq_mt5_gateway.ea import EaBridge

    ea_bridge = EaBridge.from_settings(args.ea_files_dir, args.ea_state_dir)
    auto = args.server_offset_hours == "auto"
    hours = 0.0 if auto else float(args.server_offset_hours)
    broker = Mt5Broker(
        terminal_path=args.terminal,
        portable=args.portable,
        login=args.login,
        password=password,
        server=args.server,
        server_time_offset=timedelta(hours=hours),
        timeout_ms=args.mt5_timeout_ms,
    )
    clock = ServerClock(configured_offset_hours=hours, source="manual")

    async def calibrate(trigger: str, server: str | None) -> None:
        await calibrate_clock(broker, clock, trigger=trigger, auto=auto, server=server)

    def advance_clock() -> None:
        apply_clock(broker, clock)

    async def poll() -> None:
        if auto:
            advance_clock()
        await broker.poll()

    async def serve() -> int:
        await broker.connect()
        try:
            account = await broker.account()
        except BrokerConnectionError:
            if admin_token is None:
                raise
            account = None  # not logged in yet: the api sends the active DEMO account
            print("maq-gateway: the terminal is not logged into an account yet; waiting for "
                  "POST /admin/session (data routes answer until then with an error)")  # fmt: skip
        if account is not None and account.kind.value != "demo":
            print(
                f"Refusing to serve: the terminal is logged into a {account.kind.value.upper()} "
                "account. Phase 2 allows DEMO accounts only.",
                file=sys.stderr,
            )
            await broker.close()
            return 3
        unverified = None
        if args.login is not None and not _same(account, args.login, args.server):
            unverified = (f"the terminal does not report the --login account "
                          f"{mask_login(args.login)} on {args.server}")  # fmt: skip
            if admin_token is None:
                print(f"Refusing to serve: {unverified}.", file=sys.stderr)
                await broker.close()
                return 2
            print(f"maq-gateway: {unverified}; the session starts degraded (nothing is served) "
                  "until POST /admin/session verifies a DEMO account", file=sys.stderr)  # fmt: skip
        if account is not None and unverified is None:
            await calibrate("startup", account.server)
        elif auto:
            clock.calibrate(
                None,
                "the startup account could not be verified",
                trigger="startup",
                server=None,
            )
        scheme = "https" if args.ssl_certfile else "http"
        who = (f"DEMO account {mask_login(account.login)} on {account.server}" if account
               else "no account yet")  # fmt: skip
        print(f"maq-gateway: {who}; read-only, writes locked; listening on "
              f"{scheme}://{args.host}:{args.port}"
              + ("; admin session route enabled" if admin_token else ""))  # fmt: skip
        switch = GatewayKillSwitch(Path(args.kill_switch_file) if args.kill_switch_file else None)
        fatal: list[int] = []
        server_ref: list[Any] = []

        def on_fatal(code: int) -> None:  # a non-DEMO account could not be undone
            fatal.append(code)
            if server_ref:
                server_ref[0].should_exit = True

        bootstrap = ((int(args.login), password, args.server)
                     if args.login and password and args.server and unverified is None
                     else None)  # fmt: skip
        app = create_app(broker, token=token, poll=poll, poll_interval=args.poll_interval,
                         server_clock=clock, kill_switch=switch, admin_token=admin_token,
                         bootstrap_account=bootstrap, on_fatal=on_fatal,
                         demo_servers=demo_servers, ea_bridge=ea_bridge,
                         recalibrate=calibrate, advance_clock=advance_clock if auto else None,
                         start_degraded=unverified, tick_symbol=args.tick_symbol or None)  # fmt: skip
        config = uvicorn.Config(
            app,
            host=args.host,
            port=args.port,
            ssl_certfile=args.ssl_certfile,
            ssl_keyfile=args.ssl_keyfile,
            access_log=False,  # request lines can carry symbols and ids; keep the console quiet
            ws="websockets-sansio",
            ws_max_size=1024,  # the tick stream only speaks; whatever a listener sends ends its connection
            ws_per_message_deflate=False,
            timeout_graceful_shutdown=5,  # a frozen listener never keeps the gateway from stopping (e.g. on a non-DEMO account)
        )
        server = uvicorn.Server(config)
        server_ref.append(server)
        try:
            await server.serve()
        finally:
            await broker.close()
        if fatal:
            print("Stopped: a non-DEMO account was logged in and the previous DEMO account could "
                  "not be restored. Phase 2 allows DEMO accounts only.", file=sys.stderr)  # fmt: skip
            return fatal[0]
        return 0

    try:
        return asyncio.run(serve())
    except BrokerConnectionError as error:
        print(f"Cannot connect to MetaTrader 5: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

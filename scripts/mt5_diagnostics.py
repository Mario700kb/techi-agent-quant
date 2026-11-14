"""Read-only MT5 Demo diagnostics for the Windows test machine.

Checks, in order, and prints one line per check (``--json`` for a report file):

1. Python, platform and the MetaTrader5 package
2. the execution lock (``maq_core.safety``): broker writes must be DISABLED
3. the terminal path and ``initialize`` (connects to the running terminal)
4. ``terminal_info``: connected to the trade server, algo trading flag
5. ``account_info``: account type (must be DEMO), currency, balance, leverage;
   the login is masked
6. market data: symbol info, latest tick, its age, and recent M1 bars for each
   requested symbol (default XAUUSD and EURUSD; broker suffixes such as
   ``XAUUSD.a`` are found automatically)
7. positions and orders can be *read* (an error is reported, never shown as 0)

It never calls ``order_send`` or ``order_check`` and changes nothing in the
terminal (``tests/test_mt5_diagnostics.py`` checks that statically). Exit code
0 = all checks passed, 1 = a check failed, 2 = the account is not DEMO or the
execution lock is missing.

    uv run python scripts/mt5_diagnostics.py
    uv run python scripts/mt5_diagnostics.py --symbols XAUUSD EURUSD GBPUSD --json reports/mt5_diag.json
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from maq_core import safety
from tools.config_loader import load_yaml

ACCOUNT_KINDS = {0: "demo", 1: "contest", 2: "real"}
STALE_SECONDS = 300


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Report:
    started_at: str
    checks: list[Check] = field(default_factory=list)
    blocking: list[str] = field(default_factory=list)

    def add(self, name: str, ok: bool, detail: str, **data: Any) -> Check:
        check = Check(name, ok, detail, data)
        self.checks.append(check)
        mark = "OK  " if ok else "FAIL"
        print(f"[{mark}] {name}: {detail}")
        return check


def mask(login: Any) -> str | None:
    if login in (None, ""):
        return None
    text = str(login)
    return "*" * max(len(text) - 3, 1) + text[-3:]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--symbols", nargs="+", default=["XAUUSD", "EURUSD"])
    parser.add_argument(
        "--terminal", help="terminal64.exe (default: config / MAQ_TOOL__MT5__TERMINAL_PATH)"
    )
    parser.add_argument("--json", type=Path, help="also write the report to this file")
    return parser.parse_args(argv)


def resolve_symbol(mt5: Any, wanted: str) -> str | None:
    """``wanted`` itself, or the broker's variant of it (``XAUUSD.a``, ``XAUUSDm``, ...)."""
    if mt5.symbol_info(wanted) is not None:
        return wanted
    for info in mt5.symbols_get() or ():
        name = str(getattr(info, "name", ""))
        if name.upper().startswith(wanted.upper()):
            return name
    return None


def run(argv: list[str] | None = None, mt5: Any = None) -> int:
    args = parse_args(argv)
    report = Report(started_at=datetime.now(UTC).isoformat())

    report.add(
        "python",
        sys.version_info >= (3, 11),
        f"{platform.python_version()} on {platform.platform()}",
    )

    lock = safety.describe()
    report.add(
        "execution lock",
        bool(lock["broker_writes_locked"]),
        "broker writes DISABLED (Phase 1)"
        if lock["broker_writes_locked"]
        else "broker writes are NOT locked",
        phase=lock["phase"],
    )
    if not lock["broker_writes_locked"]:
        report.blocking.append("execution lock missing")

    if mt5 is None:
        try:
            import MetaTrader5 as mt5  # type: ignore[no-redef]
        except ImportError:
            report.add(
                "MetaTrader5 package",
                False,
                "not installed (it only exists for Windows): run `uv sync`",
            )
            return finish(report, args)
    version = getattr(mt5, "__version__", None) or "unknown"
    report.add("MetaTrader5 package", True, f"version {version}")

    mt5_cfg = load_yaml(repo_root / "config" / "tool_config.yaml").get("mt5", {})
    terminal = args.terminal or mt5_cfg.get("terminal_path")
    if not terminal or not Path(terminal).exists():
        report.add(
            "terminal path", False, f"not found: {terminal!r} (set MAQ_TOOL__MT5__TERMINAL_PATH)"
        )
        return finish(report, args)
    report.add("terminal path", True, str(terminal))

    timeout = int(mt5_cfg.get("initialize_timeout_seconds", 30)) * 1000
    if not mt5.initialize(path=str(terminal), timeout=timeout):
        report.add(
            "initialize",
            False,
            f"failed: {mt5.last_error()} (is the terminal running and logged in?)",
        )
        return finish(report, args)
    report.add("initialize", True, "connected to the terminal")
    try:
        inspect_terminal(mt5, report)
        inspect_account(mt5, report)
        for wanted in args.symbols:
            inspect_symbol(mt5, report, wanted)
        inspect_portfolio(mt5, report)
    finally:
        mt5.shutdown()
    return finish(report, args)


def inspect_terminal(mt5: Any, report: Report) -> None:
    info = mt5.terminal_info() if hasattr(mt5, "terminal_info") else None
    if info is None:
        report.add("terminal_info", False, f"no answer: {mt5.last_error()}")
        return
    connected = bool(getattr(info, "connected", False))
    report.add(
        "terminal_info",
        connected,
        f"{'connected' if connected else 'NOT connected'} to the trade server; "
        f"algo trading button {'on' if getattr(info, 'trade_allowed', False) else 'off'} "
        "(irrelevant in Phase 1: nothing is sent)",
        build=getattr(info, "build", None),
    )


def inspect_account(mt5: Any, report: Report) -> None:
    account = mt5.account_info()
    if account is None:
        report.add("account_info", False, f"no answer: {mt5.last_error()}")
        report.blocking.append("account type unknown")
        return
    data = account._asdict()
    kind = ACCOUNT_KINDS.get(int(data.get("trade_mode", -1)), "unknown")
    report.add(
        "account type",
        kind == "demo",
        f"{kind.upper()}"
        + ("" if kind == "demo" else " -- only DEMO accounts are allowed for this project"),
        login=mask(data.get("login")),
        server=data.get("server"),
    )
    if kind != "demo":
        report.blocking.append(f"account is {kind.upper()}")
    report.add(
        "account_info",
        True,
        f"{data.get('currency')} balance {data.get('balance')} equity {data.get('equity')} "
        f"leverage 1:{data.get('leverage')} login {mask(data.get('login'))} server {data.get('server')}",
    )


def inspect_symbol(mt5: Any, report: Report, wanted: str) -> None:
    symbol = resolve_symbol(mt5, wanted)
    if symbol is None:
        report.add(f"symbol {wanted}", False, "not offered by this broker")
        return
    mt5.symbol_select(symbol, True)
    info = mt5.symbol_info(symbol)
    tick = mt5.symbol_info_tick(symbol)
    if info is None or tick is None or not getattr(tick, "bid", 0):
        report.add(f"tick {symbol}", False, f"no quote: {mt5.last_error()} (market closed?)")
        return
    age = time.time() - float(getattr(tick, "time", 0))
    report.add(
        f"tick {symbol}",
        True,
        f"bid {tick.bid} ask {tick.ask} spread {getattr(info, 'spread', '?')} points; "
        f"tick age {age:,.0f}s (server time offset not applied)"
        + (" -- STALE or market closed" if age > STALE_SECONDS else ""),
        digits=getattr(info, "digits", None),
    )
    timeframe = getattr(mt5, "TIMEFRAME_M1", 1)
    rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 10)
    count = 0 if rates is None else len(rates)
    report.add(f"bars {symbol}", count > 0, f"{count} M1 bar(s) read")


def inspect_portfolio(mt5: Any, report: Report) -> None:
    positions = mt5.positions_get()
    if positions is None:
        report.add("positions", False, f"read failed: {mt5.last_error()} (unknown, not empty)")
    else:
        report.add("positions", True, f"{len(positions)} open position(s) read")
    orders = mt5.orders_get()
    if orders is None:
        report.add("orders", False, f"read failed: {mt5.last_error()}")
    else:
        report.add("orders", True, f"{len(orders)} pending order(s) read")


def finish(report: Report, args: argparse.Namespace) -> int:
    failed = [c.name for c in report.checks if not c.ok]
    code = 2 if report.blocking else (1 if failed else 0)
    print()
    if report.blocking:
        print("BLOCKING: " + "; ".join(report.blocking))
    print(f"{len(report.checks) - len(failed)} passed, {len(failed)} failed -> exit {code}")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        payload = {**asdict(report), "exit_code": code}
        args.json.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        print(f"report written to {args.json}")
    return code


if __name__ == "__main__":
    raise SystemExit(run())

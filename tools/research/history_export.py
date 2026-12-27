"""History of the five new research instruments, terminal 361 -> this computer. ``plan`` works offline; ``export`` reads.

    python tools/research/history_export.py plan
    python tools/research/history_export.py export --approve-sha256 <plan sha> --out ~/techi-data/multi-asset

Open only while ``HISTORY_RELEASE`` names the operator's decision about the right to use the broker's history (a reviewed change),
and only for the exact plan. The reader is read-only: it opens the running terminal, asks for bars of one range, prints
them and restores the symbol list. It writes no file on the server and deletes nothing.

Disk: MT5 itself downloads an instrument's history the first time it is asked (about 200 MB each, measured on 2026-12-27) and
keeps it on the terminal's partition. That is why each instrument starts only with ``MIN_FREE_MB`` free, checked again before
every file; the reader stops, it never makes room.

Never exported: 2022 and 2023 (reserved for validation), anything from 2025-09-25 on, the protected period. Gold is not
here: its registered exports are used, never a second copy.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.factory import mt5_export
from maq_api.factory import timezone as tz
from maq_api.research import datasets, instrument_spans, instruments

FORMAT: Final = "techi-history-export-plan/1"
#: the operator's written decision about usage rights; None = closed
HISTORY_RELEASE: Final[str | None] = (
    "operator 2026-12-27 (OD-55): 15 files of plan 8daa50ff for internal research on this computer. Client terms read the same day "
    "(sha256 981d72c7): 10.2(c) and 10.10 cover market data and automated software, 10.19 personal use only, 10.20 nothing to a third "
    "party, 28.7 the quotes stay the broker's; no clause names keeping or analysing a price history"
)
MIN_FREE_MB: Final = 3_500
MB_PER_NEW_INSTRUMENT: Final = 200
#: their history is already on the terminal (read on 2026-12-27)
PRESENT: Final = ("EURUSD", "US500", "XTIUSD")
FIRST: Final = {"XTIUSD": "2016-07-01"}
#: server days, end excluded. The terminal keeps 100 000 bars per timeframe: M15 does not reach back before 2022
WINDOWS: Final = {"H1": (("2016-01-04", "2021-12-31"), ("2024-01-02", "2025-09-25")), "M15": (("2024-01-02", "2025-09-25"),)}
MINUTES: Final = {"H1": 60, "M15": 15}
#: a file must reach both ends of its range and hold most of its bars (holidays and shorter sessions of earlier years aside)
EDGE: Final = timedelta(days=10)
MIN_SHARE: Final = 0.5
HOST: Final = "techi-bot"
REMOTE: Final = "sudo -n docker exec -i techi-mt5-1 timeout 300 wine 'C:\\techi\\python\\python.exe' - {args}"
COLUMNS: Final = ",".join(mt5_export.COLUMNS)

READER: Final = r'''
import hashlib, json, shutil, sys, time
from datetime import datetime, timedelta, timezone
import MetaTrader5 as mt5
symbol, tf, first, end, floor = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5])
U = timezone.utc
D = lambda s: datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=U)
T = lambda x: datetime.fromtimestamp(int(x), U).strftime("%Y.%m.%d %H:%M:%S")
def stop(text):
    print("STOP " + text); sys.stdout.flush(); sys.exit(3)
if D(end) > D("2025-09-25"): stop("range")
if shutil.disk_usage("C:\\").free // 2**20 < floor: stop("disk")
if not mt5.initialize(r"C:\Program Files\MetaTrader 5\terminal64.exe", portable=True, timeout=15000): stop("terminal")
mine = False
try:
    account = mt5.account_info()
    if account is None or account.trade_mode != 0: stop("not a DEMO account")
    known = mt5.symbol_info(symbol)
    if known is None: stop("symbol")
    if not known.select:
        mine = bool(mt5.symbol_select(symbol, True))
        if not mine: stop("symbol")
    info, rows, last, same = mt5.symbol_info(symbol), [], -1, 0
    lo, hi = int(D(first).timestamp()), int(D(end).timestamp())
    for _ in range(20):
        r = mt5.copy_rates_range(symbol, getattr(mt5, "TIMEFRAME_" + tf), D(first), D(end) - timedelta(seconds=1))
        # a request older than the kept history answers with the oldest kept bar: dropped before anything reads it
        rows = [] if r is None else [x for x in r if lo <= int(x["time"]) < hi]
        same = same + 1 if rows and len(rows) == last else 0
        if same == 3: break
        last = len(rows); time.sleep(3)
    else: stop("history still growing")
    if shutil.disk_usage("C:\\").free // 2**20 < floor: stop("disk")
    now, d = datetime.now(U), info.digits
    head = {"format": "techi-mt5-export/1", "exporter": "history_export/1", "company": account.company, "server": account.server,
        "account_kind": "demo", "symbol": symbol, "timeframe": "PERIOD_" + tf, "digits": d, "point": repr(info.point),
        "contract_size": repr(info.trade_contract_size), "tick_size": repr(info.trade_tick_size), "tick_value": repr(info.trade_tick_value),
        "volume_min": repr(info.volume_min), "volume_step": repr(info.volume_step), "currency_profit": info.currency_profit,
        "swap_mode": info.swap_mode, "swap_long": repr(info.swap_long), "swap_short": repr(info.swap_short),
        "swap_rollover3days": info.swap_rollover3days, "exported_gmt": now.strftime("%Y.%m.%d %H:%M:%S"),
        "time_basis": "broker_server_time", "requested_from": T(lo), "requested_to": T(hi),
        "first_bar": T(rows[0]["time"]), "last_bar": T(rows[-1]["time"]), "rows": len(rows), "forming_bar_excluded": "true"}
    lines = ["# %s=%s" % kv for kv in head.items()] + ["COLUMNS"]
    for x in rows:
        lines.append("%s,%.*f,%.*f,%.*f,%.*f,%d,%d,%d,,,," % (T(x["time"]), d, x["open"], d, x["high"], d, x["low"], d, x["close"],
                     x["tick_volume"], x["spread"], x["real_volume"]))
    print("\n".join(lines))
    print("END %s" % hashlib.sha256("\n".join(lines).encode()).hexdigest())
finally:
    if mine: mt5.symbol_select(symbol, False)  # only what this script chose
    mt5.shutdown()
'''.replace("COLUMNS", COLUMNS).strip()  # fmt: skip

Transport = Callable[[str, list[str]], str]


class ExportRefused(RuntimeError):
    pass


def plan() -> dict[str, Any]:
    files = []
    for row in instruments.REGISTRY:
        if row.symbol == instruments.GOLD:
            continue
        for tf in instruments.PRIORITY_TIMEFRAMES[::-1]:  # H1 first: it covers the most years
            for first, end in WINDOWS[tf]:
                first = max(first, FIRST.get(row.symbol, first))
                lo, hi = (tz.to_utc(instruments.TIMEZONE_RULE, datetime.fromisoformat(x)) for x in (first, end))
                instrument_spans.assert_window(lo, hi, instrument=row.symbol)
                weekdays = sum(1 for k in range((hi - lo).days + 1) if (lo + timedelta(days=k)).weekday() < 5)
                files.append({"symbol": row.symbol, "timeframe": tf, "first_server_day": first, "end_server_day": end,
                              "bars_at_most": weekdays * 1440 // MINUTES[tf]})  # fmt: skip
    new = [r.symbol for r in instruments.REGISTRY if r.symbol not in (*PRESENT, instruments.GOLD)]
    return {"format": FORMAT, "source": f"{instruments.SERVER}, terminal 361, read only", "files": files,
            "registry_sha256": instruments.REGISTRY_SHA256, "span_register_sha256": instrument_spans.REGISTER_SHA256,
            "reader_sha256": hashlib.sha256(READER.encode()).hexdigest(),
            "terminal_disk": {"min_free_mb": MIN_FREE_MB, "first_download": new, "estimated_mb": MB_PER_NEW_INSTRUMENT * len(new)},
            "local_mb_at_most": round(sum(f["bars_at_most"] for f in files) * 90 / 2**20, 1),
            "not_exported": "2022-2023 (validation), from 2025-09-25 on, XAUUSD (registered exports are used)",
            "handling": "stays on this computer: no Git, cloud, NAS or hosted model; nothing is deleted on the terminal"}  # fmt: skip


def sha256(body: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def over_ssh(script: str, args: list[str]) -> str:  # pragma: no cover - the real transport, never used by a test
    quoted = " ".join(f"'{a}'" for a in args)
    command = ["ssh", "-o", "BatchMode=yes", HOST, REMOTE.format(args=quoted)]
    done = subprocess.run(command, input=script, capture_output=True, text=True, timeout=400, check=False)  # noqa: S603 - fixed host, planned arguments
    if done.returncode not in (0, 3):
        raise ExportRefused(f"the reader ended with code {done.returncode}")
    return done.stdout


def received(text: str, want: dict[str, Any]) -> bytes:
    """The file as sent, checked before it is kept. An error names a rule, never a price."""
    lines = text.replace("\r\n", "\n").strip("\n").split("\n")
    if lines[-1].startswith("STOP "):
        raise ExportRefused(f"the reader stopped: {lines[-1][5:]}")
    body = "\n".join(lines[:-1])
    if lines[-1] != f"END {hashlib.sha256(body.encode()).hexdigest()}":
        raise ExportRefused("the transfer is incomplete or changed")
    # the server clock is taken from the approved rule, not from the terminal's last tick (closed market)
    meta = datasets.header(body.encode())
    exported = datetime.strptime(meta["exported_gmt"], "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC)
    offset = int((tz.to_server(instruments.TIMEZONE_RULE, exported) - exported.replace(tzinfo=None)).total_seconds())
    raw = f"# server_minus_gmt_seconds_at_export={offset}\n# server_clock_rule={instruments.TIMEZONE_RULE}\n{body}\n".encode()
    meta = datasets.header(raw)
    datasets.holdout_guard(meta)
    row = instruments.get(want["symbol"])
    wrong = instruments.check_specification(row, meta)
    if wrong or meta.get("server") != instruments.SERVER or meta.get("timeframe") != f"PERIOD_{want['timeframe']}":
        raise ExportRefused(f"not the planned contract: {'; '.join(wrong) or 'server or timeframe'}")
    try:
        export = mt5_export.parse(raw)
    except mt5_export.ExportError:
        raise ExportRefused("the rows do not parse") from None
    quality = mt5_export.quality(export)
    lo, hi = datetime.fromisoformat(want["first_server_day"]), datetime.fromisoformat(want["end_server_day"])
    if not quality["ok"] or export.rows != int(meta["rows"]) or export.time[0] < lo or export.time[-1] >= hi:
        raise ExportRefused("bars outside the planned range, in a wrong order or impossible")
    if export.time[0] > lo + EDGE or export.time[-1] < hi - EDGE or export.rows < MIN_SHARE * want["bars_at_most"]:
        raise ExportRefused("the terminal had not loaded the whole history: nothing is kept, ask again")
    return raw


def export(approved: str, out: Path, transport: Transport = over_ssh, release: str | None = HISTORY_RELEASE) -> dict[str, Any]:
    if not release:
        raise ExportRefused("closed: the right to use the broker's history has not been decided (HISTORY_RELEASE)")
    body = plan()
    if approved != sha256(body):
        raise ExportRefused("the approval names another plan")
    if approved[:8] not in release:  # a changed register is another plan: the decision does not stretch to it
        raise ExportRefused("closed: the operator's decision names another plan")
    if (Path(__file__).resolve().parents[2]) in (out.resolve(), *out.resolve().parents):
        raise ExportRefused("the files stay outside the repository")
    out.mkdir(parents=True, exist_ok=True)
    kept = []
    for f in body["files"]:
        path = out / f"{f['symbol']}_{f['timeframe']}_{f['first_server_day']}_{f['end_server_day']}.csv"
        if not path.exists():  # never asked twice, never overwritten
            args = [f["symbol"], f["timeframe"], f["first_server_day"], f["end_server_day"], str(MIN_FREE_MB)]
            raw = received(transport(READER, args), f)
            part = path.with_suffix(".part")
            part.write_bytes(raw)
            os.replace(part, path)
            path.chmod(0o400)
        data = path.read_bytes()
        kept.append({**f, "file": path.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "rows": int(datasets.header(data)["rows"]),
                     "share_of_a_full_week": round(int(datasets.header(data)["rows"]) / f["bars_at_most"], 3)})  # fmt: skip
        manifest = {"format": "techi-history-export/1", "plan_sha256": approved, "release": release, "files": kept, "complete": len(kept) == len(body["files"])}
        (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan")
    run = sub.add_parser("export")
    run.add_argument("--approve-sha256", required=True)
    run.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "plan":
        body = plan()
        print(json.dumps({**body, "plan_sha256": sha256(body), "release": HISTORY_RELEASE}, indent=1))
        return 0
    try:
        done = export(args.approve_sha256, args.out.expanduser())
    except ExportRefused as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 3
    print(json.dumps({"files": len(done["files"]), "rows": sum(f["rows"] for f in done["files"]), "complete": done["complete"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

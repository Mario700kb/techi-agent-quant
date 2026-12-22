"""``techi-daily-summary``: one message a day with the PAPER trades of Intraday and Scalping (AQ #14).

It reads two fixed, read-only queries and appends ONE line to the health-check outbox; ``techi-alert drain``
delivers it like every alert (once, rate limited). Dry run by default: prints the message, writes nothing.

* The day is the broker's session: 17:00 to 17:00 New York time, named by its closing date (Monday's starts at
  Friday's close, so nothing is left out). A run describes the last session that has ended; a second run for the
  same session writes nothing.
* The two ledgers are never added up; the evidence classes and experiments of Scalping are reported apart. Shadows
  and crypto are not included. This is monitoring of PAPER trades, never evidence for a rule or a parameter.
* The small chart shows the last five sessions: Intraday's result, and for Scalping only the reliable class of the
  current experiment.
* An unreadable database gives a ``warn`` line instead of silence. The journal gets no figure.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

from deploy.techi_ops.common import Result
from deploy.techi_ops.monitor import Monitor, OutboxNotifier, compose_command

NEW_YORK: Final = ZoneInfo("America/New_York")
CLOSE: Final = time(17)
CHECK: Final = "daily_summary"
SESSIONS: Final = 5  # in the chart
QUERY_SECONDS: Final = 120
WIDTH: Final = 32  # characters of a table line: fits a phone without wrapping
HALF: Final = 8  # cells of a chart bar on each side of the axis
DAYS: Final = ("E hënë", "E martë", "E mërkurë", "E enjte", "E premte")
MONTHS: Final = ("janar", "shkurt", "mars", "prill", "maj", "qershor", "korrik", "gusht", "shtator", "tetor",
                 "nëntor", "dhjetor")  # fmt: skip
EVIDENCE: Final = {
    "reliable": "Të besueshme",
    "inconclusive": "Të paqarta",
    "administrative": "Administr.",
}
REASONS: Final = {
    "take_profit": "objektivi",
    "stop_loss": "stop-i",
    "expired": "limiti i kohës",
    "opposite_signal": "sinjali i kundërt",
    "kill_switch": "kill switch",
    "emergency_stop": "ndalimi i emergjencës",
    "daily_breaker": "kufiri ditor i humbjes",
    "gap_unresolved": "mungesë çmimesh",
}
Row = dict[str, Any]
Line = tuple[str, str]  # (style, text): "title", "text" or "table"; alerting.py renders them


def sessions(now: datetime) -> list[date]:
    """The closing dates of the last ``SESSIONS`` ended sessions, oldest first. A holiday is a session without trades."""
    local = now.astimezone(NEW_YORK)
    day = local.date() if local.time() >= CLOSE else local.date() - timedelta(days=1)
    found: list[date] = []
    while len(found) < SESSIONS:
        if day.weekday() < 5:  # nothing closes on Saturday or Sunday
            found.insert(0, day)
        day -= timedelta(days=1)
    return found


def close_before(day: date) -> datetime:
    """The start of ``day``'s session: the close of the weekday before it (Monday's starts at Friday's close)."""
    return datetime.combine(
        day - timedelta(days=3 if day.weekday() == 0 else 1), CLOSE, NEW_YORK
    ).astimezone(UTC)


def close_of(day: date) -> datetime:
    return datetime.combine(day, CLOSE, NEW_YORK).astimezone(UTC)


def session_of(closed: str) -> date:
    """The session of a New York date that already starts at 17:00: a weekend belongs to Monday."""
    day = date.fromisoformat(closed)
    return day + timedelta(days=max(0, 7 - day.weekday()) if day.weekday() >= 5 else 0)


def query(days: Sequence[date]) -> str:
    """One JSON object per ledger; the dates are our own, never input."""
    first, start, end = (f"'{at:%Y-%m-%dT%H:%M:%SZ}'" for at in
                         (close_before(days[0]), close_before(days[-1]), close_of(days[-1])))  # fmt: skip

    def ledger(table: str, where: str, group: str, result: str, experiment: str) -> str:
        # every part is a constant of this module or our own time stamp; 17:00 + 7 h = the next day
        groups = (f"SELECT ((closed_at AT TIME ZONE 'America/New_York') + interval '7 hours')::date AS day, "  # noqa: S608
                  f"{experiment} AS experiment, {group} AS grp, close_reason AS reason, count(*) AS n, "
                  f"count(*) FILTER (WHERE {result} > 0) AS won, count(*) FILTER (WHERE {result} < 0) AS lost, "
                  f"coalesce(sum({result}), 0) AS net FROM {table} WHERE {where} AND status = 'closed' "
                  f"AND closed_at >= {first} AND closed_at < {end} "
                  f"AND close_reason IS DISTINCT FROM 'sizing_error' GROUP BY 1, 2, 3, 4")  # fmt: skip
        return (f"'opened', (SELECT count(*) FROM {table} WHERE {where} "  # noqa: S608
                f"AND opened_at >= {start} AND opened_at < {end}), "
                f"'open_now', (SELECT count(*) FROM {table} WHERE {where} AND status = 'open'), "
                f"'closed', (SELECT coalesce(jsonb_agg(g), '[]') FROM ({groups}) g)")  # fmt: skip

    intraday = ledger("signal_paper_trades", "engine = 'mt5'", "'all'", "profit", "''")
    scalping = ledger("scalp_positions", "true", "coalesce(evidence, 'inconclusive')", "net",
                      "experiment_id")  # fmt: skip
    # jsonb, not json: its text is ONE line, and Monitor.ops_data reads one line
    return (f"SELECT jsonb_build_object('intraday', jsonb_build_object({intraday}), "  # noqa: S608
            f"'scalping', jsonb_build_object({scalping}, "
            f"'experiment', (SELECT experiment_id FROM scalp_account LIMIT 1)))")  # fmt: skip


def _sum(rows: Sequence[Row], key: str) -> int:
    return sum(int(r[key]) for r in rows)


def _net(rows: Sequence[Row]) -> float:
    net = sum(float(r["net"]) for r in rows)
    if not math.isfinite(net):
        raise ValueError("a result is not a finite number")
    return net


def _pair(label: str, value: str) -> Line:
    return "table", f"{label}{value:>{WIDTH - len(label)}}"


def _reasons(rows: Sequence[Row]) -> str:
    counts: dict[str, int] = {}
    for row in rows:
        name = REASONS.get(str(row["reason"]), str(row["reason"]).replace("_", " "))
        counts[name] = counts.get(name, 0) + int(row["n"])
    return ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda i: (-i[1], i[0])))


def chart(days: Sequence[date], rows: Sequence[Row]) -> list[Line]:
    """One bar a session around a zero axis; a session without a closed trade has a dash, never a zero."""
    by_day = {day: [r for r in rows if session_of(r["day"]) == day] for day in days}
    peak = max((abs(_net(part)) for part in by_day.values()), default=0.0)
    out: list[Line] = []
    for day, part in by_day.items():
        net = _net(part)
        cells = max(1, round(HALF * abs(net) / peak)) if net else 0
        left, right = ("█" * cells if net < 0 else "", "█" * cells if net > 0 else "")
        value = f"{net:+.2f}" if part else "-"
        out.append(("table", f"{day:%d.%m} {left:>{HALF}}│{right:<{HALF}}{value:>9}"))
    return out


def report(days: Sequence[date], data: dict[str, Any]) -> list[Line]:
    day = days[-1]
    out: list[Line] = [("title", "TECHI QUANT · Raporti ditor"),
                       ("text", f"{DAYS[day.weekday()]}, {day.day} {MONTHS[day.month - 1]} {day.year} · PAPER")]  # fmt: skip

    ledger = data["intraday"]
    rows = [r for r in ledger["closed"] if session_of(r["day"]) == day]
    out += [("text", ""), ("title", "INTRADAY")]
    out.append(_pair("Rezultati", f"{_net(rows):+.2f} USD" if rows else "-"))
    out.append(_pair("Të mbyllura", str(_sum(rows, "n"))))
    if rows:
        out.append(_pair("Fituese / humbëse", f"{_sum(rows, 'won')} / {_sum(rows, 'lost')}"))
    out.append(_pair("Të hapura në seancë", str(int(ledger["opened"]))))
    out.append(_pair("Ende hapur tani", str(int(ledger["open_now"]))))
    if rows:
        out.append(("text", f"Mbyllur nga: {_reasons(rows)}"))
    out += [
        ("text", f"Rezultati, {SESSIONS} seancat e fundit (USD)"),
        *chart(days, ledger["closed"]),
    ]

    ledger = data["scalping"]
    rows = [r for r in ledger["closed"] if session_of(r["day"]) == day]
    out += [("text", ""), ("title", "SCALPING")]
    out.append(_pair("Të hapura në seancë", str(int(ledger["opened"]))))
    out.append(_pair("Ende hapur tani", str(int(ledger["open_now"]))))
    if not rows:
        out.append(_pair("Të mbyllura", "0"))
    experiments, current = sorted({str(r["experiment"]) for r in rows}), ledger["experiment"]
    for experiment in experiments:  # neither experiments nor evidence classes are ever added up
        if experiments != [current]:  # a table that is not the chart's experiment is named
            out.append(("text", f"Eksperimenti x{experiment[:8]}"))
        else:
            out.append(("text", "Të mbyllura, sipas cilësisë së provës (USD)"))
        out.append(("table", f"{'Klasa':<12}{'Nr':>3}{'Fit/Hum':>8}{'Neto':>9}"))
        own = [r for r in rows if str(r["experiment"]) == experiment]
        parts = {
            g: [r for r in own if r["grp"] == g]
            for g in [*EVIDENCE, *sorted({r["grp"] for r in own})]
        }
        for grp, part in parts.items():
            if part:
                score = f"{_sum(part, 'won')}/{_sum(part, 'lost')}"
                out.append(("table", f"{EVIDENCE.get(grp, grp)[:12]:<12}{' ' + str(_sum(part, 'n')):>3}{' ' + score:>8}"
                                     f"{f' {_net(part):+.2f}':>9}"))  # fmt: skip
        out += [
            ("text", f"{EVIDENCE.get(grp, grp)}: {_reasons(part)}")
            for grp, part in parts.items()
            if part
        ]
    if current:
        named = f" x{current[:8]}" if experiments not in ([], [current]) else ""
        reliable = [
            r for r in ledger["closed"] if (r["experiment"], r["grp"]) == (current, "reliable")
        ]
        out += [
            ("text", f"Neto{named}, vetëm të besueshmet, {SESSIONS} seancat e fundit (USD)"),
            *chart(days, reliable),
        ]
    return [*out, ("text", ""), ("text", "Vetëm për monitorim. Dy llogaritë nuk mblidhen bashkë.")]


def bounded(args: Sequence[str]) -> Result:
    """Like ``common.run_command``, but a hanging database becomes a warning instead of a killed unit."""
    try:
        done = subprocess.run(list(args), capture_output=True, text=True, check=False,  # noqa: S603
                              stdin=subprocess.DEVNULL, timeout=QUERY_SECONDS)  # fmt: skip
    except subprocess.TimeoutExpired:
        return Result(124, "", "")
    return Result(done.returncode, done.stdout, done.stderr)


def plain(lines: Sequence[Line]) -> str:
    return "\n".join(text for _, text in lines)


def already_written(outbox: Path, session: str) -> bool:
    try:
        text = outbox.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    for line in text.splitlines():
        if CHECK in line:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("session") == session and event.get("report"):
                return True
    return False


def main(argv: list[str] | None = None, now: Callable[[], datetime] = lambda: datetime.now(UTC),
         monitor: Monitor | None = None) -> int:  # fmt: skip
    parser = argparse.ArgumentParser(prog="techi-daily-summary", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    parser.add_argument("--project-dir", default="/opt/techi")
    parser.add_argument("--env-file", default="/opt/techi/techi.env")
    parser.add_argument("--outbox", type=Path, default=Path("/var/lib/techi-ops/alerts.jsonl"))
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    if monitor is None:
        overlays = os.environ.get("TECHI_COMPOSE_OVERLAYS", "").split()
        extra = os.environ.get("TECHI_EXTRA_ENV_FILES", "").split()
        if not overlays:
            print(
                "techi-daily-summary: REFUSED: load /etc/techi/compose-stack.env first",
                file=sys.stderr,
            )
            return 2
        try:
            command = compose_command(args.project_dir, [args.env_file, *extra], overlays)
            monitor = Monitor(command, run=bounded)
        except ValueError as error:
            print(f"techi-daily-summary: REFUSED: {error}", file=sys.stderr)
            return 2
    moment = now()
    days = sessions(moment)
    session = days[-1].isoformat()
    if args.execute and already_written(args.outbox, session):
        print(f"techi-daily-summary: session {session} was written already")
        return 0
    event: dict[str, Any] = {"ts": moment.strftime("%Y-%m-%dT%H:%M:%SZ"), "check": CHECK, "from": "ok",
                             "session": session}  # fmt: skip
    data = monitor.ops_data(query(days))
    try:
        lines = report(days, data) if data is not None else None
    except (KeyError, TypeError, ValueError):
        lines = None
    if lines is None:
        event |= {"to": "warn", "detail": f"the trades of session {session} could not be read"}
    else:
        event |= {
            "to": "ok",
            "detail": f"daily PAPER summary of session {session}",
            "report": lines,
        }
    if not args.execute:
        print(plain(lines) if lines else event["detail"])
        print("DRY RUN: nothing written; add --execute")
        return 0 if lines else 1
    try:
        OutboxNotifier(args.outbox).send(event)
    except OSError as error:  # the timer's later runs of the day try again
        print(f"techi-daily-summary: not written ({type(error).__name__})", file=sys.stderr)
        return 1
    print(f"techi-daily-summary: session {session} {'written' if lines else 'NOT READABLE'}")
    return 0 if lines else 1

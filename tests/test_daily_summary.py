"""AQ #14: the daily PAPER summary. Synthetic rows only; the query runs on PostgreSQL when a test server is given."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from deploy.techi_ops import alerting, daily_summary
from deploy.techi_ops.common import Result
from deploy.techi_ops.monitor import Monitor
from tests.markers import posix_only
from tests.test_alert_mail import drain, pki
from tests.test_alert_telegram import Api, api, write_config

__all__ = ["api", "pki"]  # the fixtures

NOW = datetime(2026, 12, 22, 22, 10, tzinfo=UTC)  # Tuesday 17:10 in New York
DAYS = daily_summary.sessions(NOW)
A, B = "a" * 32, "b" * 32


def row(grp: str, reason: str, won: int, lost: int, net: Any, experiment: str = "", day: str = "2026-12-22",
        ) -> dict[str, Any]:  # fmt: skip
    return {"day": day, "experiment": experiment, "grp": grp, "reason": reason, "n": won + lost, "won": won,
            "lost": lost, "net": net}  # fmt: skip


def data(
    intraday: Sequence[dict[str, Any]] = (), scalping: Sequence[dict[str, Any]] = ()
) -> dict[str, Any]:
    return {"intraday": {"opened": 3, "open_now": 1, "closed": list(intraday)},
            "scalping": {"opened": 4, "open_now": 0, "closed": list(scalping), "experiment": A}}  # fmt: skip


DATA = data([row("all", "take_profit", 1, 0, 20.5), row("all", "stop_loss", 0, 2, -15.25),
             row("all", "expired", 1, 0, 99.0, day="2026-12-18")],
            [row("reliable", "stop_loss", 0, 2, -7.0, A), row("inconclusive", "expired", 1, 0, 3.0, A)])  # fmt: skip


def shown(value: dict[str, Any]) -> str:
    return daily_summary.plain(daily_summary.report(DAYS, value))


class FakeMonitor:
    def __init__(self, value: dict[str, Any] | None) -> None:
        self.value = value

    def ops_data(self, query: str) -> dict[str, Any] | None:
        return self.value


def run(outbox: Path, value: dict[str, Any] | None, *extra: str, now: datetime = NOW) -> int:
    return daily_summary.main(["--outbox", str(outbox), *extra], now=lambda: now,
                              monitor=FakeMonitor(value))  # type: ignore[arg-type]  # fmt: skip


@pytest.mark.parametrize(("now", "day", "start", "end"), [
    ("2026-12-22T22:10", "2026-12-22", "2026-12-21T22:00", "2026-12-22T22:00"),
    ("2026-12-22T21:59", "2026-12-21", "2026-12-18T22:00", "2026-12-21T22:00"),  # Monday starts at Friday's close
    ("2026-12-20T12:00", "2026-12-18", "2026-12-17T22:00", "2026-12-18T22:00"),  # a Sunday: Friday's session
    ("2026-07-07T21:10", "2026-07-07", "2026-07-06T21:00", "2026-07-07T21:00"),  # US summer time
    ("2026-03-09T21:10", "2026-03-09", "2026-03-06T22:00", "2026-03-09T21:00"),  # over the clock change
])  # fmt: skip
def test_the_day_is_the_brokers_session(now: str, day: str, start: str, end: str) -> None:
    days = daily_summary.sessions(datetime.fromisoformat(now).replace(tzinfo=UTC))
    assert len(days) == daily_summary.SESSIONS and days == sorted(set(days))
    got = (days[-1], daily_summary.close_before(days[-1]), daily_summary.close_of(days[-1]))
    assert got == (
        date.fromisoformat(day),
        *(datetime.fromisoformat(x).replace(tzinfo=UTC) for x in (start, end)),
    )


def test_a_weekend_close_belongs_to_monday() -> None:
    assert [daily_summary.session_of(f"2026-12-{d}").day for d in (18, 19, 20, 21)] == [
        18,
        21,
        21,
        21,
    ]


def test_ledgers_evidence_classes_and_experiments_are_never_added_up() -> None:
    text = shown(DATA)
    assert re.search(r"Rezultati +\+5\.25 USD", text) and re.search(
        r"Fituese / humbëse +1 / 2", text
    )
    assert re.search(r"Të besueshme +2 +0/2 +-7\.00", text) and re.search(
        r"Të paqarta +1 +1/0 +\+3\.00", text
    )
    assert "Të besueshme: stop-i 2" in text and "Të paqarta: limiti i kohës 1" in text
    for total in (
        "-4.00",
        "+1.25",
        "Eksperimenti",
    ):  # scalping added up, both ledgers added up, one experiment
        assert total not in text
    text = shown(
        data(
            scalping=[
                row("reliable", "expired", 1, 0, 2.0, A),
                row("reliable", "expired", 1, 0, 5.0, B),
            ]
        )
    )
    assert "Neto xaaaaaaaa, vetëm" in text
    assert (
        "Eksperimenti xaaaaaaaa" in text
        and "Eksperimenti xbbbbbbbb" in text
        and "+7.00" not in text
    )


def test_the_chart_has_a_bar_a_session_and_no_invented_zero() -> None:
    lines = [t for _, t in daily_summary.chart(DAYS, DATA["intraday"]["closed"])]
    assert [line[:5] for line in lines] == ["16.12", "17.12", "18.12", "21.12", "22.12"]
    assert "│████████" in lines[2] and "+99.00" in lines[2]
    assert "│█ " in lines[4] and lines[0].endswith(" -") and "█" not in lines[0]
    [loss] = [
        t for _, t in daily_summary.chart(DAYS[-1:], [row("reliable", "stop_loss", 0, 1, -2.0, A)])
    ]
    assert "████████│" in loss
    chart = shown(data(scalping=[row("inconclusive", "expired", 1, 0, 3.0, A),
                                 row("reliable", "expired", 1, 0, 5.0, B)])).split("vetëm të besueshmet")[1]  # fmt: skip
    assert "█" not in chart  # only the reliable class of the current experiment


def test_every_table_line_fits_a_phone() -> None:
    big = data(
        [row("all", "stop_loss", 0, 99, -1234.56)],
        [row("administrative", "kill_switch", 0, 99, -1234.56, A)],
    )
    for value in (DATA, big, data()):
        lines = daily_summary.report(DAYS, value)
        assert {len(t) for style, t in lines if style == "table"} == {daily_summary.WIDTH}


def test_a_table_of_an_earlier_experiment_is_named() -> None:
    text = shown(data(scalping=[row("reliable", "expired", 1, 0, 5.0, B)]))
    assert "Eksperimenti xbbbbbbbb" in text and "Neto xaaaaaaaa, vetëm" in text


def test_table_columns_never_run_together() -> None:
    text = shown(data(scalping=[row("reliable", "expired", 100, 120, -12345.67, A)]))
    assert "Të besueshme 220 100/120 -12345.67" in text


def test_odd_rows_are_shown_or_refused_never_hidden() -> None:
    assert "other" in shown(data(scalping=[row("other", "expired", 1, 0, 1.0, A)]))
    with pytest.raises(ValueError, match="finite"):
        shown(data([row("all", "expired", 1, 0, "NaN")]))
    assert shown(data()).count("Të mbyllura") == 2


@posix_only
def test_dry_run_writes_nothing_and_a_session_is_written_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outbox = tmp_path / "alerts.jsonl"
    assert run(outbox, DATA) == 0 and not outbox.exists()
    capsys.readouterr()
    assert run(outbox, DATA, "--execute") == 0
    assert run(outbox, DATA, "--execute", now=NOW + timedelta(hours=3)) == 0
    assert len(outbox.read_text().splitlines()) == 1
    assert "5.25" not in capsys.readouterr().out  # the journal gets no figure
    assert run(outbox, DATA, "--execute", now=NOW + timedelta(days=1)) == 0
    assert len(outbox.read_text().splitlines()) == 2


@posix_only
@pytest.mark.parametrize("value", [None, {}, {"intraday": None, "scalping": None},
                                   data([row("all", "expired", 1, 0, "NaN")])])  # fmt: skip
def test_unreadable_data_is_a_warning_and_the_next_run_can_still_report(
    tmp_path: Path, value: dict[str, Any] | None
) -> None:
    outbox = tmp_path / "alerts.jsonl"
    assert run(outbox, value, "--execute") == 1
    event = json.loads(outbox.read_text())
    assert event["to"] == "warn" and "report" not in event
    assert run(outbox, DATA, "--execute") == 0
    assert "report" in json.loads(outbox.read_text().splitlines()[-1])


def test_a_hanging_database_is_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(daily_summary, "QUERY_SECONDS", 0.2)
    assert (
        daily_summary.bounded([sys.executable, "-c", "import time; time.sleep(30)"]).returncode
        == 124
    )


@posix_only
def test_the_chat_gets_a_formatted_report(tmp_path: Path, api: Api) -> None:
    run(tmp_path / "alerts.jsonl", DATA, "--execute")
    assert drain(tmp_path, write_config(tmp_path), "--execute") == 0
    [message] = api.sent
    assert message["parse_mode"] == "HTML"
    text = message["text"]
    assert text.startswith("<b>TECHI QUANT · Raporti ditor</b>\nE martë, 22 dhjetor 2026 · PAPER\n")
    assert re.sub(r"</?(b|pre)>", "", text) == shown(DATA)


def test_report_text_cannot_break_or_leak_into_the_message() -> None:
    lines = [
        ["table", "<b>&\n10.1.2.3 12345678"],
        ["title", "x" * 900],
        ["no pair"],
        *[["table", "&" * 200]] * 79,
    ]
    text = alerting._report_html(alerting._report({"report": lines}))
    assert text.startswith("<pre>&lt;b&gt;&amp; &lt;address&gt; &lt;number&gt;</pre>\n<b>xxx")
    assert text.endswith("</pre>") and len(re.sub(r"&\w+;", "&", text)) < 4000
    masked = alerting._report_html(
        [("text", "1.1.1.1 " * 25)] * 80
    )  # masking makes the text longer
    assert len(re.sub(r"&\w+;", "&", masked)) < 4096
    assert alerting._report({}) == alerting._report({"report": "text"}) == []


def test_the_query_reads_only_and_only_columns_that_exist() -> None:
    from maq_api.db import models

    sql = daily_summary.query(DAYS)
    assert (
        not re.search(r"(?i)\b(insert|update|delete|drop|alter|entry_price|exit_price)\b", sql)
        and ";" not in sql
    )
    for model, names in ((models.SignalPaperTrade, "engine status opened_at closed_at close_reason profit"),
                         (models.ScalpAccount, "experiment_id"),
                         (models.ScalpPosition, "experiment_id status opened_at closed_at close_reason net evidence")):  # fmt: skip
        assert model.__tablename__ in sql and set(names.split()) <= set(
            model.__table__.columns.keys()
        )


@pytest.mark.skipif(
    not os.environ.get("MAQ_TEST_POSTGRES_URL"), reason="needs MAQ_TEST_POSTGRES_URL"
)
def test_the_query_on_postgresql_through_the_monitors_reader() -> None:
    import sqlalchemy as sa

    start, end = daily_summary.close_before(DAYS[-1]), daily_summary.close_of(DAYS[-1])
    inside, before = start + timedelta(hours=1), start - timedelta(seconds=1)
    old = daily_summary.close_before(DAYS[0]) - timedelta(seconds=1)
    engine = sa.create_engine(os.environ["MAQ_TEST_POSTGRES_URL"])
    with (
        engine.connect() as db
    ):  # temporary tables hide the real ones; the transaction is rolled back
        db.execute(sa.text("CREATE TEMP TABLE signal_paper_trades (engine text, status text, opened_at timestamptz, "
                           "closed_at timestamptz, close_reason text, profit float)"))  # fmt: skip
        db.execute(sa.text("CREATE TEMP TABLE scalp_positions (experiment_id text, status text, opened_at timestamptz, "
                           "closed_at timestamptz, close_reason text, net float, evidence text)"))  # fmt: skip
        db.execute(sa.text("CREATE TEMP TABLE scalp_account (experiment_id text)"))
        db.execute(sa.text("INSERT INTO scalp_account VALUES ('x1')"))
        paper = sa.text("INSERT INTO signal_paper_trades VALUES (:e, :s, :o, :c, :r, :p)")
        for e, s, o, c, r, p in [("mt5", "closed", inside, inside, "take_profit", 4.0),
                                 ("mt5", "closed", before, start, "stop_loss", -1.0),
                                 ("mt5", "closed", before, before, "stop_loss", -9.0),  # the session before
                                 ("mt5", "closed", old, old, "stop_loss", -9.0),  # older than the chart
                                 ("mt5", "closed", inside, end, "stop_loss", -9.0),  # the next session
                                 ("mt5", "closed", inside, inside, "sizing_error", 0.0),
                                 ("mt5", "open", before, None, None, None),
                                 ("binance_spot", "closed", inside, inside, "stop_loss", -9.0)]:  # fmt: skip
            db.execute(paper, {"e": e, "s": s, "o": o, "c": c, "r": r, "p": p})
        scalp = sa.text("INSERT INTO scalp_positions VALUES (:x, :s, :o, :c, :r, :n, :e)")
        for x, s, o, c, r, n, e in [("x1", "closed", inside, inside, "expired", 2.0, "reliable"),
                                    ("x1", "closed", inside, inside, "expired", 3.0, None),
                                    ("x1", "cancelled", None, None, None, None, None),
                                    ("x1", "reserved", None, None, None, None, None)]:  # fmt: skip
            db.execute(scalp, {"x": x, "s": s, "o": o, "c": c, "r": r, "n": n, "e": e})

        def psql(args: Sequence[str]) -> Result:  # what `psql -At` prints: the value as text
            raw = db.connection.cursor().execute(f"SELECT ({args[-1]})::text").fetchone()
            return Result(0, "SET\n" + raw[0] + "\n", "")

        value = Monitor(["docker"], run=psql).ops_data(daily_summary.query(DAYS))
        db.rollback()
    engine.dispose()
    assert value is not None
    assert (value["intraday"]["opened"], value["intraday"]["open_now"]) == (3, 1)
    closed = {(r["day"], r["reason"]): r["net"] for r in value["intraday"]["closed"]}
    assert closed == {
        ("2026-12-22", "take_profit"): 4,
        ("2026-12-22", "stop_loss"): -1,
        ("2026-12-21", "stop_loss"): -9,
    }
    scalping = value["scalping"]
    assert (scalping["opened"], scalping["open_now"], scalping["experiment"]) == (2, 0, "x1")
    assert sorted((r["grp"], r["net"]) for r in scalping["closed"]) == [
        ("inconclusive", 3),
        ("reliable", 2),
    ]
    assert "+3.00 USD" in shown(value)


def test_the_entry_point_refuses_without_the_stack_file() -> None:
    root = Path(__file__).resolve().parents[1]
    done = subprocess.run([sys.executable, str(root / "deploy/bin/techi-daily-summary")], capture_output=True,
                          text=True, check=False, env={"PATH": os.environ["PATH"]})  # fmt: skip
    assert done.returncode == 2 and "compose-stack.env" in done.stderr

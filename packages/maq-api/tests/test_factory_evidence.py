"""SF-2: the MT5 export reader, the dataset register and the evidence of C-01/02/03, C-07, C-18."""

from __future__ import annotations

import io
import json
import random
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import BrokerAccount, FactoryDataset, FactoryTrial, MarketSnapshot
from maq_api.factory import evidence, indicators, mt5_export
from maq_api.factory.registry import register

REPO = Path(__file__).resolve().parents[3]
V02 = "SF-XAU-M5-MOM-001.v0.2.yaml"
OFFSET = timedelta(hours=2)  # broker server time = UTC + 2 h in this fixture


def export_bytes(n: int = 700, *, shift_ema: float = 0.0, shift_rsi: float = 0.0, atr_extra: float = 0.0,
                 bid_side: bool = True, end_utc: datetime | None = None, account: str = "demo",
                 server: str = "Test-Demo", swap_long: str = "-45.5") -> tuple[bytes, list[Any]]:  # fmt: skip
    rng = random.Random(11)
    end = end_utc or datetime(2026, 11, 23, 10, 0, tzinfo=UTC)
    times_utc = [end - timedelta(minutes=5 * (n - i)) for i in range(n)]
    close = [3600.0]
    for _ in range(n - 1):
        close.append(round(close[-1] + rng.uniform(-2, 2), 2))
    open_ = [close[0], *close[:-1]]
    high = [round(max(o, c) + rng.uniform(0, 1), 2) for o, c in zip(open_, close, strict=True)]
    low = [round(min(o, c) - rng.uniform(0, 1), 2) for o, c in zip(open_, close, strict=True)]
    e20, e50 = indicators.ema(close, 20), indicators.ema(close, 50)
    r14, a14 = indicators.rsi(close, 14), indicators.atr(high, low, close, 14)
    lines = ["# format=techi-mt5-export/1", "# company=Test Broker", f"# server={server}",
             f"# account_kind={account}", "# symbol=XAUUSD", "# timeframe=PERIOD_M5", "# digits=2",
             "# point=0.01", "# contract_size=100", "# tick_size=0.01", "# tick_value=1",
             "# volume_min=0.01", "# volume_step=0.01", "# currency_profit=USD", "# swap_mode=1",
             f"# swap_long={swap_long}", "# swap_short=12.25", "# swap_rollover3days=3",
             f"# server_minus_gmt_seconds_at_export={int(OFFSET.total_seconds())}", "# time_basis=broker_server_time",
             "# timezone_status=TIMEZONE_UNVERIFIED", "# requested_from=2026.11.20 00:00:00",
             "# requested_to=2026.11.23 12:00:00", "# terminal_build=4755", "# exporter=TechiFactoryExport 1.00",
             ",".join(mt5_export.COLUMNS)]  # fmt: skip

    def f(v: float | None, extra: float = 0.0) -> str:
        return "" if v is None else f"{v + extra:.8f}"

    for i in range(n):
        server = (times_utc[i] + OFFSET).strftime("%Y.%m.%d %H:%M:%S")
        lines.append(f"{server},{open_[i]:.2f},{high[i]:.2f},{low[i]:.2f},{close[i]:.2f},10,23,0,"
                     f"{f(e20[i], shift_ema)},{f(e50[i])},{f(r14[i], shift_rsi)},{f(a14[i], atr_extra)}")  # fmt: skip
    # recorded quotes, eight per bar at its tick times: bid bars hold every bid inside high/low (one
    # bid at the high, so its ask leaves the range); for ask bars the asks sit inside and a bid
    # falls below the low
    quotes = []
    for i in range(n):
        for k in range(8):
            t = times_utc[i] + timedelta(seconds=10 + 35 * k)
            level = low[i] + (high[i] - low[i]) * k / 7
            if bid_side:
                quotes.append((t, level, level + 0.23))
            else:
                quotes.append((t, level - 0.23, level))
    return ("\n".join(lines) + "\n").encode(), quotes


class TestReader:
    def test_a_correct_export_passes_the_indicator_evidence(self) -> None:
        data, _ = export_bytes()
        exp = mt5_export.parse(data)
        assert exp.rows == 700 and exp.meta["symbol"] == "XAUUSD" and exp.timeframe_minutes == 5
        q = mt5_export.quality(exp)
        assert q["ok"] and q["duplicates"] == 0 and q["gaps_under_24h"] == 0
        ev = mt5_export.indicator_evidence(exp)
        assert ev["verdict"] == "PASS" and all(
            ev[k]["verdict"] == "PASS" for k in ("ema20", "ema50", "rsi14", "atr14")
        )
        assert ev["ema50"]["compared"] == 700 - indicators.ready_from("ema", 50)

    @pytest.mark.parametrize(("kwargs", "name", "verdict"), [
        ({"shift_ema": 0.02}, "ema20", "FAIL"),      # above 0.01 USD/oz
        ({"shift_rsi": 0.2}, "rsi14", "FAIL"),       # above 0.1 RSI point
        ({"atr_extra": 0.5}, "atr14", "DOCUMENTED"), # ATR: measured and documented, never hidden
    ])  # fmt: skip
    def test_differences_beyond_the_approved_tolerances_are_reported(
        self, kwargs: dict[str, float], name: str, verdict: str
    ) -> None:
        ev = mt5_export.indicator_evidence(mt5_export.parse(export_bytes(**kwargs)[0]))  # type: ignore[arg-type]
        assert ev[name]["verdict"] == verdict
        assert ev["verdict"] == ("FAIL" if verdict == "FAIL" else "PASS")
        assert ev[name]["max_abs_diff"] == pytest.approx(next(iter(kwargs.values())), abs=1e-6)

    def test_bid_bars_are_recognised_and_ask_bars_fail(self) -> None:
        data, quotes = export_bytes()
        assert mt5_export.bid_basis_evidence(mt5_export.parse(data), quotes)["verdict"] == "PASS"
        data, quotes = export_bytes(bid_side=False)
        result = mt5_export.bid_basis_evidence(mt5_export.parse(data), quotes)
        assert (
            result["verdict"] == "FAIL"
            and result["bid_below_low"] > 0
            and result["ask_above_high"] == 0
        )
        assert (
            mt5_export.bid_basis_evidence(mt5_export.parse(data), [])["verdict"] == "INCONCLUSIVE"
        )

    def test_the_legacy_close_proximity_result_is_kept_but_never_decides(self) -> None:
        """Operator decision 2026-11-23: the replaced C-07 method stays in the record beside the
        containment verdict, information only."""
        data, quotes = export_bytes()
        exp = mt5_export.parse(data)
        # one more bid per bar 5 s before its end, at the bar low (inside the range): its close is
        # usually nearer the ask, so the legacy test fails while every bid stays inside the bar
        utc = mt5_export.utc_times(exp)
        late = [
            (utc[i] + timedelta(minutes=5, seconds=-5), exp.low[i], exp.low[i] + 0.23)
            for i in range(exp.rows)
        ]
        res = mt5_export.bid_basis_evidence(exp, quotes + late)
        legacy = res["legacy_close_proximity"]
        assert legacy["method"] == "close_proximity" and legacy["verdict"] == "FAIL"
        assert legacy["informational_only"] is True and legacy["compared"] >= 100
        assert (
            res["method"] == "containment" and res["verdict"] == "PASS"
        )  # the legacy FAIL decides nothing
        assert (
            mt5_export.bid_basis_evidence(exp, [])["legacy_close_proximity"]["verdict"]
            == "INCONCLUSIVE"
        )

    def test_a_wrong_time_alignment_or_too_few_quotes_is_inconclusive(self) -> None:
        data, quotes = export_bytes()
        exp = mt5_export.parse(data)
        shifted = [(t + timedelta(hours=1), b, a) for t, b, a in quotes]  # quotes one hour off
        res = mt5_export.bid_basis_evidence(exp, shifted)
        assert res["verdict"] == "INCONCLUSIVE" and "alignment" in res["reason"]
        assert (
            mt5_export.bid_basis_evidence(exp, quotes[:500])["verdict"] == "INCONCLUSIVE"
        )  # < 1000 quotes
        ok = mt5_export.bid_basis_evidence(exp, quotes)
        assert (
            ok["method"] == "containment"
            and ok["bid_inside_share"] == 1.0
            and ok["bid_below_low"] == 0
        )
        assert (
            ok["alignment_bid_inside_share"]["+2h"] == 1.0
            and ok["alignment_bid_inside_share"]["+1h"] < 1.0
        )

    @pytest.mark.parametrize(("mutate", "match"), [
        (lambda d: d.replace(b"account_kind=demo", b"account_kind=real"), "DEMO"),
        (lambda d: d.replace(b"techi-mt5-export/1", b"other/1"), "not a techi-mt5-export"),
        (lambda d: d.replace(b"time,open", b"when,open"), "columns"),
        (lambda d: d.replace(b"PERIOD_M5", b"PERIOD_M7"), "timeframe"),
        # IC-2a audit: the server is the isolation key; a file cannot relabel itself
        (lambda d: d + b"# server=MetaQuotes-Demo\n", "header line after the column header"),
        (lambda d: d.replace(b"# symbol=XAUUSD", b"# server=MetaQuotes-Demo\n# symbol=XAUUSD"), "server given twice"),
        (lambda d: d.replace(b"time,open", b"# note=x\ntime,open") + b"# server=Other\n", "after the column header"),
    ])  # fmt: skip
    def test_a_wrong_file_is_refused(self, mutate: Callable[[bytes], bytes], match: str) -> None:
        with pytest.raises(mt5_export.ExportError, match=match):
            mt5_export.parse(mutate(export_bytes(n=80)[0]))

    def test_quality_reports_duplicates_and_bad_bars_without_fixing_them(self) -> None:
        data, _ = export_bytes(n=60)
        lines = data.decode().splitlines()
        lines.insert(30, lines[29])  # a duplicate bar
        exp = mt5_export.parse(("\n".join(lines)).encode())
        q = mt5_export.quality(exp)
        assert q["duplicates"] == 1 and not q["ok"] and exp.rows == 61


def ticks_bytes(quotes: list[Any], *, utf16: bool = False) -> bytes:
    """An MT5 tick export (server time, ms) of ``quotes``; every other row changes the bid only."""
    lines = ["<DATE>\t<TIME>\t<BID>\t<ASK>\t<LAST>\t<VOLUME>\t<FLAGS>"]
    for k, (t, b, a) in enumerate(quotes):
        st = t + OFFSET
        stamp = st.strftime("%Y.%m.%d\t%H:%M:%S.") + f"{st.microsecond // 1000:03d}"
        lines.append(f"{stamp}\t{b:.2f}\t{a:.2f}\t\t\t6")
        if k % 2:  # a bid-only change one millisecond later (ask unchanged, empty field)
            st2 = st + timedelta(milliseconds=1)
            lines.append(
                st2.strftime("%Y.%m.%d\t%H:%M:%S.")
                + f"{st2.microsecond // 1000:03d}\t{b:.2f}\t\t\t\t2"
            )
    text = "\r\n".join(lines) + "\r\n"
    return b"\xff\xfe" + text.encode("utf-16-le") if utf16 else text.encode("ascii")


class TestTicks:
    def test_a_tick_export_is_read_in_server_time_and_moved_to_utc(self) -> None:
        data, quotes = export_bytes()
        exp = mt5_export.parse(data)
        for utf16 in (False, True):
            ticks = mt5_export.parse_ticks(ticks_bytes(quotes[:50], utf16=utf16), exp)
            assert ticks.quotes[:2] == [(t, round(b, 2), round(a, 2)) for t, b, a in quotes[:2]]
            t1, b1, a1 = ticks.quotes[1]
            assert ticks.quotes[2] == (
                t1 + timedelta(milliseconds=1),
                b1,
                a1,
            )  # empty ask: unchanged
            assert len(ticks.quotes) == 75 and ticks.rows == 75 and ticks.skipped == 0
        assert (
            mt5_export.bid_basis_evidence(
                exp, mt5_export.parse_ticks(ticks_bytes(quotes), exp).quotes
            )["verdict"]
            == "PASS"
        )

    @pytest.mark.parametrize(("body", "match"), [
        (b"", "empty"), (b"<DATE>\t<TIME>\t<LAST>\n", "columns"),
        (b"<DATE>\t<TIME>\t<BID>\t<ASK>\n2026.11.23\t10:00:00.000\tx\t1\n", "row 2"),
        (b"<DATE>\t<TIME>\t<BID>\t<ASK>\n2026.11.23\t10:00:00.000\t1.0\t\n", "both bid and ask"),
    ])  # fmt: skip
    def test_a_wrong_tick_file_is_refused(self, body: bytes, match: str) -> None:
        with pytest.raises(mt5_export.ExportError, match=match):
            mt5_export.parse_ticks(body, mt5_export.parse(export_bytes(n=80)[0]))


# --------------------------------------------------------------------------- recorded evidence
def _setup(
    make_client: Callable[..., TestClient], gateway: str | None = "Test-Demo"
) -> tuple[TestClient, str]:
    client = make_client()
    context = client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        row, _ = register(db, Path(context.settings.config_dir), V02, "op")
        if gateway is not None:  # the gateway's active DEMO account (its quotes are of this server)
            db.add(BrokerAccount(label="gw", server=gateway, login="1000001", account_kind="demo",
                                 is_active=True, status="connected"))  # fmt: skip
        return client, row.id


def _record_quotes(db: Any, quotes: list[Any]) -> None:
    for t, b, a in quotes:
        db.add(MarketSnapshot(instrument="XAUUSD", bid=b, ask=a, quote_time=t, source="mt5-gateway",
                              data_origin="demo", broker_server="Test-Demo"))  # fmt: skip
    db.flush()


def test_evidence_clears_its_requirements_and_c16_stays_open(
    make_client: Callable[..., TestClient],
) -> None:
    client, version = _setup(make_client)
    database = client.app.state.context.database  # type: ignore[attr-defined]
    data, quotes = export_bytes()
    with database.session() as db:
        for t, b, a in quotes:
            db.add(
                MarketSnapshot(
                    instrument="XAUUSD",
                    bid=b,
                    ask=a,
                    quote_time=t,
                    source="mt5-gateway",
                    data_origin="demo",
                    broker_server="Test-Demo",  # recorded under the active account (0013)
                )
            )
        db.flush()
        result = evidence.mt5_evidence(db, version, data, "op")
        assert (
            result["indicators"]["verdict"] == "PASS" and result["bid_basis"]["verdict"] == "PASS"
        )
        assert result["dataset"]["created"] is True
        again = evidence.mt5_evidence(db, version, data, "op")
        assert again["dataset"]["created"] is False  # the same file is one dataset
        cost = evidence.broker_costs(db, version, server="Test-Demo", commission_per_lot=7.0, currency="USD",
                                     source="broker contract specification page, 2026-11-23", operator="op")  # fmt: skip
        assert cost.verdict == "RECORDED" and cost.result["swap"]["swap_long"] == "-45.5"  # type: ignore[index]
        st = evidence.status(db, version)
    assert set(st["satisfied"]) == {"C-01", "C-02", "C-03", "C-07", "C-18"}
    assert [b.split()[0] for b in st["open"]] == ["C-16", "D-SF-9"] and st[
        "backtest_ready"
    ] is False
    assert st["timezone"] == {"status": "TIMEZONE_UNVERIFIED"}  # no GMT+2/+3 assumption
    detail = client.get(f"/api/v1/factory/versions/{version}").json()
    assert (
        detail["evidence_needed"] == 1
        and len(detail["evidence"]) == 5
        and not detail["backtest_ready"]
        and detail["timezone"]["status"] == "TIMEZONE_UNVERIFIED"
    )
    with database.session() as db:
        rows = list(db.scalars(select(FactoryTrial).order_by(FactoryTrial.id)))
        assert all(r.kind.startswith("evidence_") for r in rows)
        assert rows[0].prev_hash is None and all(
            rows[i].prev_hash == rows[i - 1].row_hash for i in range(1, len(rows))
        )
        ds = db.scalars(select(FactoryDataset)).one()
        q = ds.quality or {}
        assert q["timezone"]["status"] == "TIMEZONE_UNVERIFIED"
        assert q["timezone"]["server_minus_gmt_seconds_at_export"] == 7200
        assert q["broker"] == {"company": "Test Broker", "server": "Test-Demo", "account_kind": "demo",
                               "terminal_build": "4755", "exporter": "TechiFactoryExport 1.00"}  # fmt: skip
        assert (
            q["symbol_spec"]["swap_long"] == "-45.5" and q["symbol_spec"]["contract_size"] == "100"
        )
        assert q["export_interval"]["requested_from"] == "2026.11.20 00:00:00"
        assert ds.id == mt5_export.parse(data).sha256 and len(ds.id) == 64
        tz = evidence.timezone_rule(db, version, server="Test-Demo", rule="gmt2_gmt3_us_dst",
                                    source="broker support e-mail 2026-11-23", operator="op")  # fmt: skip
        assert tz.verdict == "RECORDED"
        after = evidence.status(db, version)
        assert after["timezone"]["status"] == "TIMEZONE_VERIFIED"
        assert [b.split()[0] for b in after["open"]] == ["C-16"]
        with pytest.raises(evidence.EvidenceError, match="rule must be one of"):
            evidence.timezone_rule(db, version, server="Test-Demo", rule="guess", source="none given",
                                   operator="op")  # fmt: skip


def test_a_failed_comparison_keeps_the_requirement_open(
    make_client: Callable[..., TestClient],
) -> None:
    client, version = _setup(make_client)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        result = evidence.mt5_evidence(db, version, export_bytes(shift_ema=0.05)[0], "op")
        assert result["indicators"]["verdict"] == "FAIL"
        assert result["bid_basis"]["verdict"] == "INCONCLUSIVE"  # no recorded quotes in this test
        st = evidence.status(db, version)
    assert not {"C-01", "C-02", "C-03", "C-07"} & set(st["satisfied"])
    assert len(st["open"]) == 7  # six evidence items + D-SF-9


def test_evidence_needs_a_registered_version_and_a_named_source(
    make_client: Callable[..., TestClient],
) -> None:
    client, version = _setup(make_client)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        with pytest.raises(evidence.EvidenceError, match="register it first"):
            evidence.mt5_evidence(db, "0" * 64, export_bytes(n=80)[0], "op")
        with pytest.raises(evidence.EvidenceError, match="name the broker server"):
            evidence.broker_costs(db, version, server=" ", commission_per_lot=7, currency="USD",
                                  source="statement 2026-11", operator="op")  # fmt: skip
        with pytest.raises(evidence.EvidenceError, match="no registered dataset of server"):
            evidence.timezone_rule(db, version, server="Nobody-Demo", rule="fixed_utc",
                                   source="broker page 2026-11-23", operator="op")  # fmt: skip
        # IC-2a audit: no row under a server without a registered export (a typo stays a refusal)
        with pytest.raises(evidence.EvidenceError, match="no registered dataset of server"):
            evidence.broker_costs(db, version, server="Test-Demo", commission_per_lot=7, currency="USD",
                                  source="statement 2026-11", operator="op")  # fmt: skip
        assert db.scalars(select(FactoryTrial)).first() is None
        no_swap = b"\n".join(
            ln for ln in export_bytes(n=80)[0].split(b"\n") if not ln.startswith(b"# swap_long")
        )
        evidence.mt5_evidence(db, version, no_swap, "op")
        with pytest.raises(evidence.EvidenceError, match="name the source"):
            evidence.broker_costs(db, version, server="Test-Demo", commission_per_lot=7,
                                  currency="USD", source="", operator="op")  # fmt: skip
        incomplete = evidence.broker_costs(db, version, server="Test-Demo", commission_per_lot=7, currency="USD",
                                           source="statement 2026-11", operator="op")  # fmt: skip
        assert incomplete.verdict == "INCOMPLETE"  # the export of this server has no swap


def test_an_export_touching_the_validation_span_is_never_a_factory_dataset(
    make_client: Callable[..., TestClient],
) -> None:
    """H1-D1 G2: ``factory evidence-mt5`` refuses an export that touches V (synthetic bars with V-span timestamps),
    before a tick file, a quote or a row is read or recorded; the +-3 h margin covers the approximate UTC times."""
    client, version = _setup(make_client)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        for end in (
            datetime(2023, 3, 15, 10, 0, tzinfo=UTC),  # inside V
            datetime(2024, 1, 2, 3, 0, tzinfo=UTC),  # starts in late December 2023
            datetime(2024, 1, 1, 3, 0, tzinfo=UTC),
        ):  # first bars right after the boundary (margin)
            data = export_bytes(n=24 if end.day == 1 else 700, end_utc=end)[0]
            with pytest.raises(evidence.EvidenceError, match="validation span"):
                evidence.mt5_evidence(
                    db, version, data, "op", ticks=b"never read", ticks_server="Test-Demo"
                )
            with pytest.raises(evidence.EvidenceError, match="never a factory dataset"):
                evidence.register_dataset(db, mt5_export.parse(data), "op")
        assert db.scalars(select(FactoryDataset)).first() is None
        assert db.scalars(select(FactoryTrial)).first() is None
        assert (
            evidence.mt5_evidence(db, version, export_bytes()[0], "op")["dataset"]["created"]
            is True
        )


def test_the_host_command_reads_the_export_on_stdin(make_client: Callable[..., TestClient], settings: Any,
                                                    monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:  # fmt: skip
    from maq_api.cli import main

    _client, version = _setup(make_client)
    monkeypatch.setenv("MAQ_API_DATABASE_URL", settings.database_url)
    monkeypatch.setattr(sys, "stdin", type("S", (), {"buffer": io.BytesIO(export_bytes()[0])})())
    assert main(["factory", "evidence-mt5", "--version", version, "--operator", "op"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["indicators"]["verdict"] == "PASS"
    assert main(["factory", "status", "--version", version]) == 0
    status = json.loads(capsys.readouterr().out)
    assert {"C-01", "C-02", "C-03"} <= set(status["satisfied"])
    monkeypatch.setattr(sys, "stdin", type("S", (), {"buffer": io.BytesIO(b"nonsense")})())
    assert main(["factory", "evidence-mt5", "--version", version]) == 2


# --------------------------------------------------------------------------- IC-2a: per server
def test_evidence_of_two_brokers_is_never_merged(make_client: Callable[..., TestClient]) -> None:
    """MT5-A (gateway server) and MT5-B (another server, export only): each server keeps its own
    evidence; the other broker's gateway quotes never decide C-07 of an export."""
    client, version = _setup(make_client, gateway="Test-Demo")
    database = client.app.state.context.database  # type: ignore[attr-defined]
    data_a, quotes = export_bytes()
    data_b, _ = export_bytes(server="Other-Demo", swap_long="-48.6")
    with database.session() as db:
        _record_quotes(db, quotes)  # recorded by the gateway (Test-Demo)
        a = evidence.mt5_evidence(db, version, data_a, "op")
        b = evidence.mt5_evidence(db, version, data_b, "op")
        assert (
            a["bid_basis"]["verdict"] == "PASS" and a["bid_basis"]["quotes_source"] == "mt5-gateway"
        )
        assert b["indicators"]["verdict"] == "PASS"
        assert (
            b["bid_basis"]["verdict"] == "INCONCLUSIVE" and b["bid_basis"]["quotes_source"] is None
        )
        assert (
            "never another broker" in b["bid_basis"]["reason"]
            and b["bid_basis"]["gateway_server"] == "Test-Demo"
        )
        cost_b = evidence.broker_costs(db, version, server="Other-Demo", commission_per_lot=7.0, currency="USD",
                                       source="IC Markets Raw: USD 3.5 per side, 2026-11-23", operator="op")  # fmt: skip
        assert cost_b.result["swap"]["swap_long"] == "-48.6"  # type: ignore[index]  # its own export
        evidence.timezone_rule(db, version, server="Other-Demo", rule="gmt2_gmt3_us_dst",
                               source="bar alignment vs MetaQuotes-Demo + broker page", operator="op")  # fmt: skip
        st = evidence.status(db, version)
        st_a = evidence.status(db, version, "Test-Demo")
        st_b = evidence.status(db, version, "Other-Demo")
    assert (
        st["satisfied"] == {}
        and st["timezone"] == {"status": "PER_SERVER"}
        and not st["backtest_ready"]
    )
    assert set(st["by_server"]) == {"Test-Demo", "Other-Demo"} and st["ready_servers"] == []
    assert set(st_a["satisfied"]) == {"C-01", "C-02", "C-03", "C-07"}
    assert st_a["timezone"] == {"status": "TIMEZONE_UNVERIFIED"}  # B's rule is not A's
    assert set(st_b["satisfied"]) == {"C-01", "C-02", "C-03", "C-18"}  # no C-07 from A's quotes
    assert st_b["timezone"]["rule"] == "gmt2_gmt3_us_dst"
    assert {e["server"] for e in st["evidence"]} == {"Test-Demo", "Other-Demo"}
    detail = client.get(f"/api/v1/factory/versions/{version}").json()
    assert set(detail["by_server"]) == {"Test-Demo", "Other-Demo"} and detail["satisfied"] == {}
    # IC-2a audit: no merged "0 evidence needed" while nothing is ready; one count per server
    assert detail["evidence_needed"] is None and not detail["backtest_ready"]
    assert detail["evidence_needed_by_server"] == {
        "Test-Demo": 2,
        "Other-Demo": 2,
    }  # A: C-16, C-18; B: C-07, C-16
    row = client.get("/api/v1/factory/strategies").json()["versions"][0]
    assert (
        row["evidence_needed"] is None
        and row["evidence_needed_by_server"] == detail["evidence_needed_by_server"]
    )


def test_c07_of_another_server_comes_from_its_own_tick_export(
    make_client: Callable[..., TestClient],
) -> None:
    client, version = _setup(make_client, gateway="Test-Demo")
    data_b, quotes_b = export_bytes(server="Other-Demo")
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        with pytest.raises(evidence.EvidenceError, match="tick file must come from"):
            evidence.mt5_evidence(
                db, version, data_b, "op", ticks=ticks_bytes(quotes_b), ticks_server="Test-Demo"
            )
        assert (
            db.scalars(select(FactoryTrial)).first() is None
        )  # refused before anything was recorded
        res = evidence.mt5_evidence(
            db, version, data_b, "op", ticks=ticks_bytes(quotes_b), ticks_server="Other-Demo"
        )
        assert (
            res["bid_basis"]["verdict"] == "PASS"
            and res["bid_basis"]["quotes_source"] == "tick_export"
        )
        assert res["bid_basis"]["ticks"]["sha256"] and res["server"] == "Other-Demo"
        assert set(evidence.status(db, version, "Other-Demo")["satisfied"]) >= {"C-07"}


def test_gateway_quotes_from_before_the_account_activation_are_not_used(
    make_client: Callable[..., TestClient],
) -> None:
    from maq_api.security import audit

    client, version = _setup(make_client, gateway="Test-Demo")
    data, quotes = export_bytes()
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        _record_quotes(db, quotes)
        account = db.scalars(select(BrokerAccount)).one()
        # the account was (re)activated after these quotes were recorded: they may be another server's
        audit.append(db, action="broker_account.activated", target_type="broker_account",
                     target_id=account.id, actor=None, severity="warning", summary="activated",
                     details={"server": "Test-Demo"})  # fmt: skip
        db.flush()
        res = evidence.mt5_evidence(db, version, data, "op")
    assert (
        res["bid_basis"]["verdict"] == "INCONCLUSIVE" and res["bid_basis"]["gateway_quotes_since"]
    )


def test_the_timezone_command_takes_its_rule_and_server(make_client: Callable[..., TestClient], settings: Any,
                                                        monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:  # fmt: skip
    """Regression: ``maq-api factory timezone`` had no --rule option (AttributeError)."""
    from maq_api.cli import main

    _client, version = _setup(make_client)
    monkeypatch.setenv("MAQ_API_DATABASE_URL", settings.database_url)
    monkeypatch.setattr(sys, "stdin", type("S", (), {"buffer": io.BytesIO(export_bytes()[0])})())
    assert main(["factory", "evidence-mt5", "--version", version]) == 0
    capsys.readouterr()
    assert main(["factory", "timezone", "--version", version, "--server", "Test-Demo", "--rule",
                 "gmt2_gmt3_eu_dst", "--source", "C-07 alignment + broker page"]) == 0  # fmt: skip
    assert json.loads(capsys.readouterr().out)["settings"]["server"] == "Test-Demo"
    assert (
        main(
            [
                "factory",
                "timezone",
                "--version",
                version,
                "--rule",
                "fixed_utc",
                "--source",
                "x" * 6,
            ]
        )
        == 2
    )
    assert main(["factory", "status", "--version", version, "--server", "Test-Demo"]) == 0
    assert json.loads(capsys.readouterr().out)["timezone"]["rule"] == "gmt2_gmt3_eu_dst"


# --------------------------------------------------------------------------- streamed C-07 ticks
@pytest.mark.parametrize("utf16", [False, True])
def test_streamed_ticks_give_the_same_c07_as_the_loaded_path(utf16: bool) -> None:
    """IC-2a follow-up: a full tick export is evaluated in one streamed pass (no 850 MiB load); the
    counts, the alignment, the verdict and the legacy result equal the loaded path."""
    for side in (True, False):
        data, quotes = export_bytes(bid_side=side)
        exp = mt5_export.parse(data)
        raw = ticks_bytes(quotes, utf16=utf16)
        loaded = mt5_export.bid_basis_evidence(exp, mt5_export.parse_ticks(raw, exp).quotes)
        streamed, summary = mt5_export.bid_basis_from_ticks(exp, io.BytesIO(raw))
        assert streamed == loaded
        assert (
            summary["sha256"] == mt5_export.parse_ticks(raw, exp).sha256
            and summary["streamed"] is True
        )
    shifted = [(t + timedelta(hours=1), b, a) for t, b, a in quotes]
    data, _ = export_bytes()
    exp = mt5_export.parse(data)
    s, _ = mt5_export.bid_basis_from_ticks(exp, io.BytesIO(ticks_bytes(shifted)))
    assert s["verdict"] == "INCONCLUSIVE" and "alignment" in s["reason"]
    with pytest.raises(mt5_export.ExportError, match="columns"):
        mt5_export.bid_basis_from_ticks(exp, io.BytesIO(b"<DATE>\t<TIME>\t<LAST>\n"))

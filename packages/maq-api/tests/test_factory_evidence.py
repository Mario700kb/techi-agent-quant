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

from maq_api.db.models import FactoryDataset, FactoryTrial, MarketSnapshot
from maq_api.factory import evidence, indicators, mt5_export
from maq_api.factory.registry import register

REPO = Path(__file__).resolve().parents[3]
V02 = "SF-XAU-M5-MOM-001.v0.2.yaml"
OFFSET = timedelta(hours=2)  # broker server time = UTC + 2 h in this fixture


def export_bytes(n: int = 700, *, shift_ema: float = 0.0, shift_rsi: float = 0.0, atr_extra: float = 0.0,
                 bid_side: bool = True, end_utc: datetime | None = None, account: str = "demo") -> tuple[bytes, list[Any]]:  # fmt: skip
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
    lines = ["# format=techi-mt5-export/1", "# company=Test Broker", "# server=Test-Demo",
             f"# account_kind={account}", "# symbol=XAUUSD", "# timeframe=PERIOD_M5", "# digits=2",
             "# point=0.01", "# contract_size=100", "# tick_size=0.01", "# tick_value=1",
             "# volume_min=0.01", "# volume_step=0.01", "# currency_profit=USD", "# swap_mode=1",
             "# swap_long=-45.5", "# swap_short=12.25", "# swap_rollover3days=3",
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


# --------------------------------------------------------------------------- recorded evidence
def _setup(make_client: Callable[..., TestClient]) -> tuple[TestClient, str]:
    client = make_client()
    context = client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        row, _ = register(db, Path(context.settings.config_dir), V02, "op")
        return client, row.id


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
        cost = evidence.broker_costs(db, version, commission_per_lot=7.0, currency="USD",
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
        tz = evidence.timezone_rule(db, version, rule="gmt2_gmt3_us_dst",
                                    source="broker support e-mail 2026-11-23", operator="op")  # fmt: skip
        assert tz.verdict == "RECORDED"
        after = evidence.status(db, version)
        assert after["timezone"]["status"] == "TIMEZONE_VERIFIED"
        assert [b.split()[0] for b in after["open"]] == ["C-16"]
        with pytest.raises(evidence.EvidenceError, match="rule must be one of"):
            evidence.timezone_rule(db, version, rule="guess", source="none given", operator="op")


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
        with pytest.raises(evidence.EvidenceError, match="name the source"):
            evidence.broker_costs(
                db, version, commission_per_lot=7, currency="USD", source="", operator="op"
            )
        incomplete = evidence.broker_costs(db, version, commission_per_lot=7, currency="USD",
                                           source="statement 2026-11", operator="op")  # fmt: skip
        assert incomplete.verdict == "INCOMPLETE"  # no export yet: the swap is unknown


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

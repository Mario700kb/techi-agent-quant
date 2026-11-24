"""SF-2C: v0.3 schema, server time rules, the streamed spread profile and its C-16 evidence."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from maq_api.factory import evidence, spread_profile
from maq_api.factory import timezone as tz
from maq_api.factory.registry import read_file, register
from maq_api.factory.spec import load

from .test_factory_evidence import export_bytes

REPO = Path(__file__).resolve().parents[3]
V03 = "SF-XAU-M5-MOM-001.v0.3.yaml"
WEEK = [date(2026, 11, 16) + timedelta(days=i) for i in range(5)]  # Monday .. Friday


# --------------------------------------------------------------------------- synthetic ticks
def tick_lines(days: list[date], *, step: int = 10, normal: float = 0.08, rollover: float = 0.40,
               break_close: tuple[int, int] = (23, 59), reopen: tuple[int, int] = (1, 2)) -> Iterator[bytes]:  # fmt: skip
    """An MT5 tick export: one tick every ``step`` s from the reopen to the break, spread
    ``normal``; ``rollover`` in the 20 minutes before the break; every 7th row changes the bid only."""
    yield b"<DATE>\t<TIME>\t<BID>\t<ASK>\t<LAST>\t<VOLUME>\t<FLAGS>\r\n"
    n = 0
    for d in days:
        t = datetime(d.year, d.month, d.day, *reopen)
        end = datetime(d.year, d.month, d.day, *break_close)
        while t < end:
            sp = rollover if t >= end - timedelta(minutes=20) else normal
            bid = 3600 + (n % 50) * 0.01
            stamp = t.strftime("%Y.%m.%d\t%H:%M:%S.") + f"{t.microsecond // 1000:03d}"
            if n % 7 == 6:  # only the bid changes (the ask field is empty): ask unchanged
                yield f"{stamp}\t{bid:.2f}\t\t\t\t2\r\n".encode()
            else:
                yield f"{stamp}\t{bid:.2f}\t{bid + sp:.2f}\t\t\t6\r\n".encode()
            n += 1
            t += timedelta(seconds=step)


def build(lines: Any, **kw: Any) -> dict[str, Any]:
    return spread_profile.build(lines, pre_break_minutes=20, post_open_minutes=60, **kw)


# --------------------------------------------------------------------------- server time
class TestTimezone:
    @pytest.mark.parametrize(("rule", "when", "hours"), [
        ("gmt2_gmt3_us_dst", datetime(2026, 7, 1, 12, tzinfo=UTC), 3),
        ("gmt2_gmt3_us_dst", datetime(2026, 1, 15, 12, tzinfo=UTC), 2),
        ("gmt2_gmt3_us_dst", datetime(2026, 3, 10, 12, tzinfo=UTC), 3),   # US started 8 Mar
        ("gmt2_gmt3_eu_dst", datetime(2026, 3, 10, 12, tzinfo=UTC), 2),   # EU starts 29 Mar
        ("gmt2_gmt3_eu_dst", datetime(2026, 10, 27, 12, tzinfo=UTC), 2),  # EU ended 25 Oct
        ("gmt2_gmt3_us_dst", datetime(2026, 10, 27, 12, tzinfo=UTC), 3),  # US ends 1 Nov
        ("gmt2_gmt3_us_dst", datetime(2026, 11, 2, 12, tzinfo=UTC), 2),
        ("fixed_utc", datetime(2026, 7, 1, tzinfo=UTC), 0),
        ("fixed_+03", datetime(2026, 1, 1, tzinfo=UTC), 3),
        ("fixed_-05", datetime(2026, 1, 1, tzinfo=UTC), -5),
    ])  # fmt: skip
    def test_offsets_follow_the_rule(self, rule: str, when: datetime, hours: int) -> None:
        assert tz.offset(rule, when) == timedelta(hours=hours)
        assert tz.to_utc(rule, tz.to_server(rule, when)) == when

    def test_server_midnight_moves_with_dst_and_rules_are_closed(self) -> None:
        summer = tz.server_midnights("gmt2_gmt3_us_dst", datetime(2026, 7, 1, 20, tzinfo=UTC),
                                     datetime(2026, 7, 2, 23, tzinfo=UTC))  # fmt: skip
        winter = tz.server_midnights("gmt2_gmt3_us_dst", datetime(2026, 1, 14, 20, tzinfo=UTC),
                                     datetime(2026, 1, 15, 23, tzinfo=UTC))  # fmt: skip
        assert summer == [
            datetime(2026, 7, 1, 21, tzinfo=UTC),
            datetime(2026, 7, 2, 21, tzinfo=UTC),
        ]
        assert winter == [
            datetime(2026, 1, 14, 22, tzinfo=UTC),
            datetime(2026, 1, 15, 22, tzinfo=UTC),
        ]
        with pytest.raises(tz.TimezoneError):
            tz.offset("guess", datetime(2026, 1, 1, tzinfo=UTC))
        with pytest.raises(tz.TimezoneError):
            tz.offset("fixed_utc", datetime(2026, 1, 1))  # naive


# --------------------------------------------------------------------------- profile
class TestProfile:
    def test_a_week_of_ticks_gives_hours_windows_and_the_break(self) -> None:
        raw = b"".join(tick_lines(WEEK))
        r = build(tick_lines(WEEK))  # a generator: streamed, never a list
        assert r["sha256"] == hashlib.sha256(raw).hexdigest()
        assert r["complete"] and r["problems"] == [] and len(r["trading_days"]) == 5
        p = r["profile"]
        assert p["break"] == {
            "close": "23:59",
            "open": "01:02",
            "close_minute": 1439,
            "open_minute": 62,
        }
        assert p["windows"]["pre_break"]["p50"] == 0.40 and p["windows"]["post_open"]["p50"] == 0.08
        assert (
            p["windows"]["pre_break"]["window_minutes"] == 20
            and p["windows"]["post_open"]["window_minutes"] == 60
        )
        assert p["hours"]["12"]["p50"] == 0.08 and p["hours"]["12"]["p95"] == 0.08
        assert p["hours"]["23"]["p95"] == 0.08  # the window minutes are not in the hour
        assert "01" not in p["hours"]  # 01:02-01:59 is all inside the post-open window
        assert r["integrity"]["one_sided_rows"] > 0 and r["integrity"]["daily_breaks"] == 4
        assert (
            len(r["profile_sha256"]) == 64
            and r["profile_sha256"] == build(tick_lines(WEEK))["profile_sha256"]
        )

    def test_too_few_days_disorder_and_bad_rows_are_problems(self) -> None:
        assert "4 trading days (needs 5)" in build(tick_lines(WEEK[:4]))["problems"]
        lines = list(tick_lines(WEEK))
        swapped = [*lines[:100], lines[101], lines[100], *lines[102:]]
        assert any("out of order" in x for x in build(iter(swapped))["problems"])
        bad = [*lines[:50], b"2026.11.16\t01:10:xx\t1\t2\t\t\t6\r\n", *lines[50:]]
        assert any("malformed" in x for x in build(iter(bad))["problems"])
        with pytest.raises(spread_profile.ProfileError, match="columns"):
            build(iter([b"<DATE>\t<TIME>\t<LAST>\r\n"]))
        with pytest.raises(spread_profile.ProfileError, match="empty"):
            build(iter([]))

    def test_an_hour_without_enough_coverage_is_missing(self) -> None:
        lines = [
            ln for ln in tick_lines(WEEK) if b"\t14:" not in ln or ln.startswith(b"2026.11.16")
        ]
        r = build(iter(lines))
        assert r["profile"]["missing_hours"] == ["14"] and not r["complete"]


# --------------------------------------------------------------------------- v0.3 schema
class TestSpec:
    def test_v03_loads_with_one_open_decision_and_older_ids_do_not_change(self) -> None:
        cfg = REPO / "config"
        v03 = read_file(cfg, V03)
        es = v03.costs.execution_spread
        assert es is not None and es.account_type == "standard" and len(es.scenarios) == 5
        assert [b.split()[0] for b in v03.blockers() if "unresolved" in b] == ["C-19"]
        assert v03.filters is not None and v03.filters.rollover is not None
        assert v03.filters.rollover.rule == "server_session_window"
        # optional fields are left out of the canonical JSON: older versions keep their ids
        assert read_file(cfg, "SF-XAU-M5-MOM-001.v0.1.yaml").version_id().startswith("f12d8a5074c9")
        assert read_file(cfg, "SF-XAU-M5-MOM-001.v0.2.yaml").version_id().startswith("ac32c7299ce0")

    @pytest.mark.parametrize(("mutate", "match"), [
        (lambda d: d["costs"]["execution_spread"]["scenarios"].append({"name": "x", "rule": "flat"}), "flat scenario"),
        (lambda d: d["costs"]["execution_spread"].update(gate_scenarios=["nope"]), "gate scenarios"),
        (lambda d: d["costs"].pop("execution_spread"), "needs costs.execution_spread"),
        (lambda d: d["costs"].update(history_label="modeled_spread"), "must be labelled"),
        (lambda d: d["costs"]["execution_spread"]["calibration"].update(min_trading_days=3), "min_trading_days"),
    ])  # fmt: skip
    def test_invalid_cost_models_are_refused(
        self, mutate: Callable[[dict[str, Any]], Any], match: str
    ) -> None:
        data = read_file(REPO / "config", V03).model_dump(mode="json", exclude_none=True)
        mutate(data)
        with pytest.raises(ValidationError, match=match):
            load(data)


# --------------------------------------------------------------------------- C-16 evidence
def _setup(make_client: Callable[..., TestClient]) -> tuple[TestClient, str, str]:
    client = make_client()
    ctx = client.app.state.context  # type: ignore[attr-defined]
    with ctx.database.session() as db:
        v03, _ = register(db, Path(ctx.settings.config_dir), V03, "op")
        v02, _ = register(db, Path(ctx.settings.config_dir), "SF-XAU-M5-MOM-001.v0.2.yaml", "op")
        # registered exports of two servers (a server must have a dataset first)
        evidence.mt5_evidence(db, v03.id, export_bytes(server="Other-Demo")[0], "op")
        evidence.mt5_evidence(db, v03.id, export_bytes()[0], "op")
        return client, v03.id, v02.id


def test_a_confirmed_complete_profile_satisfies_c16_for_its_server_only(
    make_client: Callable[..., TestClient],
) -> None:
    client, v03, _v02 = _setup(make_client)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        unconf = evidence.spread_profile_evidence(db, v03, tick_lines(WEEK), server="Other-Demo",
                                                  account_type="standard", representativeness="unconfirmed",
                                                  source="IC Standard terminal tick export", operator="op")  # fmt: skip
        assert unconf.verdict == "RECORDED"
        assert "C-16" not in evidence.status(db, v03, "Other-Demo")["satisfied"]
        conf = evidence.spread_profile_evidence(db, v03, tick_lines(WEEK), server="Other-Demo",
                                                account_type="standard", representativeness="confirmed",
                                                source="IC Standard live quote log, confirmed", operator="op")  # fmt: skip
        assert conf.verdict == "PASS" and conf.settings["server"] == "Other-Demo"
        assert conf.result["profile"]["windows"]["pre_break"]["p50"] == 0.40  # type: ignore[index]
        assert "C-16" in evidence.status(db, v03, "Other-Demo")["satisfied"]
        assert (
            "C-16" not in evidence.status(db, v03, "Test-Demo")["satisfied"]
        )  # never another broker's
        assert evidence.latest_spread_profile(db, v03, "Other-Demo").id == conf.id  # type: ignore[union-attr]
        assert evidence.latest_spread_profile(db, v03, "Test-Demo") is None
        short = evidence.spread_profile_evidence(db, v03, tick_lines(WEEK[:3]), server="Other-Demo",
                                                 account_type="standard", representativeness="confirmed",
                                                 source="three days only", operator="op")  # fmt: skip
        assert short.verdict == "FAIL"


def test_the_profile_needs_a_v03_version_the_account_type_and_a_known_server(
    make_client: Callable[..., TestClient],
) -> None:
    client, v03, v02 = _setup(make_client)
    kw: dict[str, Any] = {"account_type": "standard", "representativeness": "confirmed",
                          "source": "tick export", "operator": "op"}  # fmt: skip
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        with pytest.raises(evidence.EvidenceError, match=r"no costs\.execution_spread"):
            evidence.spread_profile_evidence(db, v02, tick_lines(WEEK), server="Other-Demo", **kw)
        with pytest.raises(evidence.EvidenceError, match="standard account"):
            evidence.spread_profile_evidence(db, v03, tick_lines(WEEK), server="Other-Demo",
                                             **{**kw, "account_type": "raw"})  # fmt: skip
        with pytest.raises(evidence.EvidenceError, match="no registered dataset of server"):
            evidence.spread_profile_evidence(db, v03, tick_lines(WEEK), server="Typo-Demo", **kw)
        with pytest.raises(evidence.EvidenceError, match="representativeness"):
            evidence.spread_profile_evidence(db, v03, tick_lines(WEEK), server="Other-Demo",
                                             **{**kw, "representativeness": "maybe"})  # fmt: skip


def test_the_host_command_streams_the_ticks_from_stdin(make_client: Callable[..., TestClient], settings: Any,
                                                       monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:  # fmt: skip
    from maq_api.cli import main

    _client, v03, _ = _setup(make_client)
    monkeypatch.setenv("MAQ_API_DATABASE_URL", settings.database_url)
    monkeypatch.setattr(
        sys, "stdin", type("S", (), {"buffer": io.BytesIO(b"".join(tick_lines(WEEK)))})()
    )
    assert main(["factory", "spread-profile", "--version", v03, "--server", "Other-Demo", "--account-type",
                 "standard", "--representativeness", "confirmed", "--source", "IC Standard ticks"]) == 0  # fmt: skip
    out = json.loads(capsys.readouterr().out)
    assert out["verdict"] == "PASS" and out["settings"]["server"] == "Other-Demo"
    assert out["profile"]["break"]["close"] == "23:59" and len(out["profile_sha256"]) == 64
    assert main(["factory", "spread-profile", "--version", v03, "--server", "Other-Demo"]) == 2


# --------------------------------------------------------------------------- representativeness
def widen(line: bytes, extra: float) -> bytes:
    cells = line.split(b"\t")
    if cells[3]:
        cells[3] = f"{float(cells[3]) + extra:.2f}".encode()
    return b"\t".join(cells)


def test_comparing_a_live_log_with_the_history_measures_the_markup() -> None:
    history = list(tick_lines(WEEK[:1]))
    same = spread_profile.compare(iter(history[:500]), iter(history))
    assert (
        same["matched"] == 499 and same["equal_spread_share"] == 1.0 and same["median_diff"] == 0.0
    )
    # the account receives the same bids with a 0.07 wider ask (a Standard markup)
    marked = [history[0], *(widen(ln, 0.07) for ln in history[1:500])]
    r = spread_profile.compare(iter(marked), iter(history))
    assert r["matched_share"] > 0.99 and r["median_diff"] == pytest.approx(0.07)


def test_the_mt5_tools_are_demo_only_and_have_no_trade_code() -> None:
    tools = sorted((REPO / "tools" / "mt5").glob("*.mq5"))
    assert {p.name for p in tools} >= {"TechiFactoryExport.mq5", "TechiSpreadLogger.mq5"}
    for path in tools:
        text = path.read_text(encoding="utf-8")
        assert "ACCOUNT_TRADE_MODE_DEMO" in text and "REFUSED" in text, path.name
        for forbidden in (
            "OrderSend",
            "CTrade",
            "PositionOpen",
            "Trade.mqh",
            "OrderCheck",
            "ACCOUNT_LOGIN",
        ):
            assert forbidden not in text, (path.name, forbidden)


# --------------------------------------------------------------------------- source texts (bug fix)
def test_a_source_over_300_characters_is_refused_never_cut(
    make_client: Callable[..., TestClient],
) -> None:
    """Trial 6 (2026-11-24) was stored cut at 300 characters; a source is now kept whole or refused."""
    client, v03, _ = _setup(make_client)
    long, exact = "x" * 301, "y" * 300
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        for call in (
            lambda src: evidence.broker_costs(db, v03, server="Test-Demo", commission_per_lot=0, currency="USD",
                                              source=src, operator="op"),
            lambda src: evidence.timezone_rule(db, v03, server="Test-Demo", rule="fixed_utc", source=src, operator="op"),
            lambda src: evidence.spread_profile_evidence(db, v03, tick_lines(WEEK), server="Test-Demo",
                                                         account_type="standard", representativeness="unconfirmed",
                                                         source=src, operator="op"),
        ):  # fmt: skip
            with pytest.raises(evidence.EvidenceError, match="301 characters; the limit is 300"):
                call(long)
            assert call(exact).settings["source"] == exact  # stored whole


# --------------------------------------------------------------------------- rollback compatibility
def test_a_version_in_a_newer_format_is_listed_not_crashing_the_page(
    make_client: Callable[..., TestClient], settings: Any, monkeypatch: pytest.MonkeyPatch, capsys: Any,
) -> None:  # fmt: skip
    """A build rolled back under a version registered by a newer build (a format field it does not
    know) lists that version as unreadable; every other version keeps working."""
    from maq_api.cli import main
    from maq_api.db.models import FactoryStrategyVersion

    client, v03, v02 = _setup(make_client)
    ctx = client.app.state.context  # type: ignore[attr-defined]
    future = read_file(REPO / "config", V03).model_dump(mode="json", exclude_none=True)
    future["costs"]["a_future_cost_model"] = {"kind": "unknown to this build"}
    with ctx.database.session() as db:
        db.add(FactoryStrategyVersion(id="f" * 64, strategy_id="SF-XAU-M5-MOM-001", version_label="9.9",
                                      status="RESEARCH", engine="agent_quant_mt5", instrument="XAUUSD",
                                      timeframe="M5", spec=future, source_file="future.yaml", registered_by="op"))  # fmt: skip
    listed = client.get("/api/v1/factory/strategies")
    assert listed.status_code == 200
    rows = {v["version_id"]: v for v in listed.json()["versions"]}
    assert rows["f" * 64]["readable"] is False and rows["f" * 64]["backtest_ready"] is False
    assert "newer specification format" in rows["f" * 64]["blockers"][0]
    assert "readable" not in rows[v03] and rows[v03]["version"] == "0.3"  # readable rows unchanged
    gone = client.get(f"/api/v1/factory/versions/{'f' * 64}")
    assert gone.status_code == 409 and "newer specification format" in gone.json()["detail"]
    assert client.get(f"/api/v1/factory/versions/{v02}").status_code == 200
    with (
        ctx.database.session() as db,
        pytest.raises(evidence.EvidenceError, match="cannot read version"),
    ):
        evidence.status(db, "f" * 64)
    monkeypatch.setenv("MAQ_API_DATABASE_URL", settings.database_url)
    assert main(["factory", "status", "--version", "f" * 64]) == 2
    assert "cannot read version" in capsys.readouterr().err


# --------------------------------------------------------------------------- C-16 measured markup
def _shift(line: bytes, bid_adj: float, ask_adj: float) -> bytes:
    cells = line.split(b"\t")
    if cells[2]:
        cells[2] = f"{float(cells[2]) + bid_adj:.2f}".encode()
    if cells[3]:
        cells[3] = f"{float(cells[3]) + ask_adj:.2f}".encode()
    return b"\t".join(cells)


def test_a_measured_constant_markup_models_the_account_profile() -> None:
    history = list(tick_lines(WEEK[:2]))  # two days of the base history
    live = [
        history[0],
        *(_shift(ln, -0.05, 0.05) for ln in history[1:]),
    ]  # the account's live quotes
    m = spread_profile.measure_markup(iter(live), iter(history))
    assert m["constant"] and m["joined"] >= 10_000
    assert (m["bid_adjust"], m["ask_adjust"], m["spread_adjust"]) == (
        -0.05,
        0.05,
        pytest.approx(0.10),
    )
    base = build(tick_lines(WEEK))
    modeled = spread_profile.apply_markup(base, m)
    assert modeled["profile"]["hours"]["12"]["p50"] == pytest.approx(0.18)  # 0.08 + 0.10
    assert modeled["profile"]["windows"]["pre_break"]["p95"] == pytest.approx(0.50)  # 0.40 + 0.10
    assert modeled["base_profile_sha256"] == base["profile_sha256"] != modeled["profile_sha256"]
    assert modeled["profile"]["modeled"]["from_profile_sha256"] == base["profile_sha256"]
    # a markup that is not one constant, or too short an overlap, is refused
    noisy = [
        history[0],
        *(_shift(ln, -0.05, 0.05 + 0.01 * (k % 3)) for k, ln in enumerate(history[1:])),
    ]
    assert not spread_profile.measure_markup(iter(noisy), iter(history))["constant"]
    short = spread_profile.measure_markup(iter(live[:500]), iter(history))
    assert not short["constant"] and "joined quotes" in short["problems"][0]
    with pytest.raises(spread_profile.ProfileError, match="not a measured constant"):
        spread_profile.apply_markup(base, short)


def test_the_c16_evidence_records_the_modeled_profile_with_its_sources(
    make_client: Callable[..., TestClient],
) -> None:
    client, v03, _ = _setup(make_client)
    history = b"".join(tick_lines(WEEK[:2]))
    live = b"".join(
        [*tick_lines(WEEK[:2])][:1]
        + [_shift(ln, -0.05, 0.05) for ln in list(tick_lines(WEEK[:2]))[1:]]
    )
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        t = evidence.spread_profile_evidence(db, v03, tick_lines(WEEK), server="Other-Demo", account_type="standard",
                                             representativeness="confirmed", source="base 5 days + measured markup",
                                             operator="op", markup=(live, history))  # fmt: skip
        assert t.verdict == "PASS" and t.result["markup"]["spread_adjust"] == pytest.approx(0.10)  # type: ignore[index]
        assert t.settings["markup_files"] == {"live_log_sha256": hashlib.sha256(live).hexdigest(),
                                              "history_sha256": hashlib.sha256(history).hexdigest()}  # fmt: skip
        assert t.result["profile"]["hours"]["12"]["p50"] == pytest.approx(0.18)  # type: ignore[index]
        with pytest.raises(evidence.EvidenceError, match="markup refused"):
            evidence.spread_profile_evidence(db, v03, tick_lines(WEEK), server="Other-Demo", account_type="standard",
                                             representativeness="confirmed", source="too short an overlap",
                                             operator="op", markup=(live[:20_000], history))  # fmt: skip


# --------------------------------------------------------------------------- v0.3.1 (operator B2)
def test_v031_differs_from_v03_only_in_the_gate_scenarios_and_c19() -> None:
    cfg = REPO / "config"
    a = read_file(cfg, V03).model_dump(mode="json", exclude_none=True)
    t = read_file(cfg, "SF-XAU-M5-MOM-001.v0.3.1.yaml")
    b = t.model_dump(mode="json", exclude_none=True)
    assert t.version_id().startswith("8a083990295c") and t.blockers()[0].split()[0] != "C-19"
    assert not [x for x in t.blockers() if "unresolved" in x]
    assert {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)} == {
        "version",
        "costs",
        "conventions",
    }
    assert {
        k for k in a["costs"].keys() | b["costs"].keys() if a["costs"].get(k) != b["costs"].get(k)
    } == {"execution_spread"}
    ea, eb = a["costs"]["execution_spread"], b["costs"]["execution_spread"]
    assert {k for k in ea.keys() | eb.keys() if ea.get(k) != eb.get(k)} == {"gate_scenarios"}
    assert eb["gate_scenarios"] == ["profile_base", "profile_stress", "flat_0.25"]
    assert [x["id"] for x, y in zip(a["conventions"], b["conventions"], strict=True) if x != y] == [
        "C-19"
    ]
    assert next(c for c in b["conventions"] if c["id"] == "C-19")["status"] == "resolved"

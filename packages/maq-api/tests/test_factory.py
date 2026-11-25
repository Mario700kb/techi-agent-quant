"""Strategy Factory SF-1: the declarative format, the version registry and spread profiles."""

from __future__ import annotations

import copy
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from maq_api.db.models import (
    BrokerAccount,
    FactoryCostProfile,
    FactoryStrategyVersion,
    MarketSnapshot,
)
from maq_api.factory import costs
from maq_api.factory.spec import StrategySpec, load

REPO = Path(__file__).resolve().parents[3]
OFFICIAL = REPO / "config" / "strategies" / "SF-XAU-M5-MOM-001.v0.1.yaml"
DECIDED = REPO / "config" / "strategies" / "SF-XAU-M5-MOM-001.v0.2.yaml"
FILE = OFFICIAL.name


def official() -> dict[str, Any]:
    data = yaml.safe_load(OFFICIAL.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


# --------------------------------------------------------------------------- the format
class TestFormat:
    def test_the_official_file_holds_the_operators_specification(self) -> None:
        spec = load(official())
        assert (spec.strategy_id, spec.version, spec.status) == (
            "SF-XAU-M5-MOM-001",
            "0.1",
            "RESEARCH",
        )
        assert (spec.engine, spec.instrument, spec.timeframe) == ("agent_quant_mt5", "XAUUSD", "M5")
        ind = spec.indicators
        assert (ind["ema20"].kind, ind["ema20"].period, ind["ema50"].period) == ("ema", 20, 50)
        assert (ind["rsi14"].kind, ind["rsi14"].period, ind["atr14"].kind, ind["atr14"].period) == (
            "rsi",
            14,
            "atr",
            14,
        )
        assert (ind["atr14_avg50"].kind, ind["atr14_avg50"].period, ind["atr14_avg50"].source) == (
            "sma",
            50,
            "atr14",
        )
        assert ind["hh10"].period == ind["ll10"].period == 10
        assert (
            ind["hh10"].exclude_current and ind["ll10"].exclude_current
        )  # breakout excludes the signal bar
        buy, sell = (next(e for e in spec.entries if e.side == s) for s in ("buy", "sell"))
        assert [(c.low, c.high) for c in buy.all if c.op == "between"] == [(55, 70)]
        assert [(c.low, c.high) for c in sell.all if c.op == "between"] == [(30, 45)]
        for entry in (buy, sell):
            filt = next(c for c in entry.all if c.left == "atr14")
            assert filt.op == "gt" and filt.right.factor == 0.8 and filt.right.of == "atr14_avg50"  # type: ignore[union-attr]
        assert (
            spec.exits.stop_loss_atr,
            spec.exits.take_profit_atr,
            spec.exits.max_bars,
            spec.exits.trailing,
        ) == (1.5, 2.0, 12, "none")
        r = spec.risk
        assert (
            r.risk_per_trade,
            r.max_positions,
            r.max_trades_per_day,
            r.max_daily_loss,
            r.cooldown_bars,
        ) == (0.0025, 1, 10, 0.02, 3)
        ex = spec.execution
        assert ex.closed_bars_only and ex.intrabar_conflict == "sl_first"
        assert (ex.buy.entry, ex.buy.exit, ex.sell.entry, ex.sell.exit) == (
            "ask",
            "bid",
            "bid",
            "ask",
        )
        assert spec.costs.model_dump(exclude_none=True) == dict.fromkeys(
            ("spread", "commission", "slippage", "swap"), "required"
        )
        assert spec.optimisation == "none"

    def test_every_open_point_is_an_unresolved_convention_and_blocks_a_backtest(self) -> None:
        spec = load(official())
        assert len(spec.conventions) == 18 and all(
            c.status == "unresolved" for c in spec.conventions
        )
        assert all(c.affects and c.options for c in spec.conventions)
        assert len(spec.blockers()) == 18

    def test_a_version_is_ready_only_when_every_convention_is_decided(self) -> None:
        data = official()
        for c in data["conventions"]:
            c.update(status="resolved", decision=c["proposal"])
        assert load(data).blockers() == []
        data["conventions"][0]["decision"] = None
        with pytest.raises(ValidationError, match="needs its decision"):
            load(data)

    def test_the_version_id_is_the_hash_of_the_content(self) -> None:
        a, b = load(official()), load(official())
        assert a.version_id() == b.version_id() and len(a.version_id()) == 64
        changed = official()
        changed["risk"]["cooldown_bars"] = 4
        assert load(changed).version_id() != a.version_id()
        reordered = official()
        reordered["indicators"] = dict(reversed(list(reordered["indicators"].items())))
        assert load(reordered).version_id() == a.version_id()  # key order does not matter

    @pytest.mark.parametrize(("mutate", "match"), [
        (lambda d: d.update(unknown=1), "Extra inputs"),
        (lambda d: d["indicators"].update(x={"kind": "ema", "period": 5, "source": "nope"}), "unknown source"),
        (lambda d: d["entries"][0]["all"].append({"op": "gt", "left": "ghost", "right": 1}), "unknown references"),
        (lambda d: d["risk"].update(risk_per_trade=0.05), "hard limit"),
        (lambda d: d["risk"].update(max_daily_loss=0.5), "hard limit"),
        (lambda d: d["exits"].update(atr="ema20"), "atr indicator"),
        (lambda d: d["entries"][0]["all"].append({"op": "between", "left": "rsi14", "low": 70, "high": 55, "bounds": "inclusive"}), "low < high"),
        (lambda d: d["entries"][0]["all"].append({"op": "gt", "left": "rsi14"}), "needs right"),
        (lambda d: d["execution"].update(buy={"entry": "bid", "exit": "bid"}), "BUY enters at the ask"),
        (lambda d: d.update(engine="binance_spot"), "long only"),
        (lambda d: d["indicators"].update(close={"kind": "sma", "period": 3}), "price field"),
        (lambda d: d["indicators"].update(a={"kind": "sma", "period": 3, "source": "b"}, b={"kind": "sma", "period": 3, "source": "a"}), "cycle"),
        (lambda d: d.update(optimisation="grid"), "optimisation"),
        (lambda d: d["costs"].update(spread="ignored"), "costs"),
    ])  # fmt: skip
    def test_invalid_specifications_are_refused(
        self, mutate: Callable[[dict[str, Any]], None], match: str
    ) -> None:
        data = copy.deepcopy(official())
        mutate(data)
        with pytest.raises(ValidationError, match=match):
            StrategySpec.model_validate(data)


class TestDecidedVersion:
    """v0.2: the operator's decisions of 2026-11-23 on C-01..C-18."""

    def test_every_convention_is_decided_and_only_evidence_blocks_the_backtest(self) -> None:
        spec = load(yaml.safe_load(DECIDED.read_text(encoding="utf-8")))
        assert spec.version == "0.2" and all(
            c.status == "resolved" and c.decision for c in spec.conventions
        )
        needs = [b for b in spec.blockers() if "needs evidence" in b]
        assert len(needs) == len(spec.blockers()) == 6
        assert {b.split()[0] for b in needs} == {"C-01", "C-02", "C-03", "C-07", "C-16", "C-18"}

    def test_the_operators_corrections_are_in_the_rules(self) -> None:
        spec = load(yaml.safe_load(DECIDED.read_text(encoding="utf-8")))
        assert spec.execution.veto is not None and spec.execution.veto.deadline_seconds == 120
        assert (
            spec.execution.veto.on_late == "skip"
            and spec.execution.gap_fill == "first_executable_price"
        )
        assert (spec.risk.daily_loss_basis, spec.risk.on_daily_loss) == (
            "realized_and_unrealized",
            "block_new_entries",
        )
        f = spec.filters
        assert f is not None and f.rollover is not None and f.rollover.multiple == 2.0
        assert f.weekend_close_buffer_minutes == 30 and f.spread_gate == "above_hour_p95"
        c = spec.costs
        assert c.spread_model == "at_time" and c.spread_stress == "hour_p95"
        assert (
            c.slippage_scenarios == [0.0, 0.10, 0.30]
            and c.performance_scenarios_exclude_zero_slippage
        )
        assert c.commission_source == c.swap_source == "broker_verified"
        assert (
            "NOT assumed equivalent to MT5"
            in next(x for x in spec.conventions if x.id == "C-03").decision
        )  # type: ignore[operator]
        # the strategy's own rules are unchanged from v0.1
        base = load(official())
        assert spec.indicators == base.indicators and spec.entries == base.entries
        assert spec.exits == base.exits and spec.version_id() != base.version_id()

    def test_the_historical_spread_is_point_in_time_and_labelled_modeled(self) -> None:
        """CONDITIONAL GO 2026-11-23: no information from the future; results say modeled_spread."""
        spec = load(yaml.safe_load(DECIDED.read_text(encoding="utf-8")))
        c = spec.costs
        assert (
            c.history_spread == "bar_spread_point_in_time" and c.history_label == "modeled_spread"
        )
        assert (
            c.spread_statistics is not None
            and c.spread_statistics.history == "trailing_bar_spreads"
        )
        assert c.spread_statistics.trailing_days == 28
        assert spec.filters is not None and spec.filters.rollover is not None
        assert spec.filters.rollover.source == "spread_statistics"
        req = {x.id: " ".join(x.requires or []) for x in spec.conventions}
        assert (
            "approved tolerance of 0.01" in req["C-01"]
            and "approved tolerance of 0.1" in req["C-02"]
        )

    @pytest.mark.parametrize(("mutate", "match"), [
        (lambda d: d["costs"].pop("spread_statistics"), "need costs.spread_statistics"),
        (lambda d: d["costs"].update(history_label=None), "modeled_spread"),
        (lambda d: d["costs"]["spread_statistics"].update(history="whole_dataset"), "trailing_bar_spreads"),
        (lambda d: d["filters"]["rollover"].update(source="representative_profile"), "spread_statistics"),
    ])  # fmt: skip
    def test_future_information_cannot_be_declared(self, mutate: Callable[[dict[str, Any]], None],
                                                   match: str) -> None:  # fmt: skip
        data = yaml.safe_load(DECIDED.read_text(encoding="utf-8"))
        mutate(data)
        with pytest.raises(ValidationError, match=match):
            load(data)

    def test_an_optional_field_left_out_does_not_change_the_id(self) -> None:
        canonical = load(official()).canonical()
        assert (
            '"filters"' not in canonical
            and '"veto"' not in canonical
            and '"requires"' not in canonical
        )


def test_the_factory_has_no_path_to_paper_a_broker_or_an_order() -> None:
    """SF-1 is research only: its modules import nothing that trades, simulates a fill or orders."""
    import ast

    root = REPO / "packages" / "maq-api" / "src" / "maq_api"
    files = [*sorted((root / "factory").glob("*.py")), root / "routes" / "factory.py"]
    forbidden = ("signal_paper", "maq_brokers", "maq_engine", "order", "broker", "execution", "safety",
                 "analysis", "crypto_strategy", "market")  # fmt: skip
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])  # fmt: skip
            for name in names:
                parts = name.split(".")
                assert not any(f in parts or parts[0].startswith(f) for f in forbidden), (
                    path.name,
                    name,
                )


# --------------------------------------------------------------------------- the registry (API)
def test_a_bundled_file_is_registered_once_and_never_changes(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    listing = client.get("/api/v1/factory/strategies").json()
    bundled = {b["file"]: b for b in listing["bundled"]}
    assert listing["versions"] == [] and bundled[FILE]["registered"] is False
    decided = bundled["SF-XAU-M5-MOM-001.v0.2.yaml"]
    assert (
        decided["open_conventions"] == 0
        and decided["evidence_needed"] == 6
        and not decided["backtest_ready"]
    )
    assert bundled[FILE]["backtest_ready"] is False and bundled[FILE]["open_conventions"] == 18
    first = client.post("/api/v1/factory/versions", json={"file": FILE})
    assert first.status_code == 201 and first.json()["created"] is True
    version_id = first.json()["version_id"]
    assert version_id == load(official()).version_id()
    again = client.post("/api/v1/factory/versions", json={"file": FILE})
    assert again.status_code == 200 and again.json()["created"] is False
    detail = client.get(f"/api/v1/factory/versions/{version_id}").json()
    assert detail["spec"]["strategy_id"] == "SF-XAU-M5-MOM-001" and detail["registered_by"]
    assert len(detail["blockers"]) == 19 and detail["blockers"][-1].startswith(
        "D-SF-9 TIMEZONE_UNVERIFIED"
    )
    listing = client.get("/api/v1/factory/strategies").json()
    assert [v["version_id"] for v in listing["versions"]] == [version_id]
    events = client.get("/api/v1/events", params={"limit": 50}).json()
    items = events["items"] if isinstance(events, dict) else events
    assert sum(e["code"] == "factory_version_registered" for e in items) == 1
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        row = db.get(FactoryStrategyVersion, version_id)
        assert row is not None
        row.status = "APPROVED_PAPER"
        with pytest.raises(RuntimeError, match="append-only"):
            db.flush()
        db.rollback()


def test_the_same_label_with_other_content_is_refused(make_client: Callable[..., TestClient],
                                                       settings: Any) -> None:  # fmt: skip
    client = make_client()
    assert client.post("/api/v1/factory/versions", json={"file": FILE}).status_code == 201
    changed = official()
    changed["description"] = "edited without a new version label"
    (Path(settings.config_dir) / "strategies" / "SF-XAU-M5-MOM-001.v0.1.yml").write_text(
        yaml.safe_dump(changed), encoding="utf-8")  # fmt: skip
    clash = client.post("/api/v1/factory/versions", json={"file": "SF-XAU-M5-MOM-001.v0.1.yml"})
    assert clash.status_code == 409 and clash.json()["error"] == "version_label_taken"


@pytest.mark.parametrize(("body", "status"), [
    ({"file": "../../etc/passwd"}, 422),
    ({"file": "SF-NOPE.v1.0.yaml"}, 404),
    ({"file": FILE, "spec": {}}, 422),  # SF-1 accepts no specification over the API
])  # fmt: skip
def test_only_bundled_files_can_be_registered(make_client: Callable[..., TestClient],
                                              body: dict[str, Any], status: int) -> None:  # fmt: skip
    assert make_client().post("/api/v1/factory/versions", json=body).status_code == status


def test_the_factory_needs_a_session(make_client: Callable[..., TestClient]) -> None:
    client = make_client(authenticated=False)
    assert client.get("/api/v1/factory/strategies").status_code == 401
    assert client.post("/api/v1/factory/versions", json={"file": FILE}).status_code in (401, 403)


def test_an_unknown_version_is_404(make_client: Callable[..., TestClient]) -> None:
    assert make_client().get("/api/v1/factory/versions/" + "0" * 64).status_code == 404


# --------------------------------------------------------------------------- spread profile
MONDAY = datetime(2026, 11, 23, 8, 0, tzinfo=UTC)


def quotes(db: Any, rows: list[tuple[datetime, float, float]], instrument: str = "XAUUSD") -> None:
    for (
        t,
        bid,
        ask,
    ) in rows:  # recorded under the gateway's account on Test-Demo (v03.4.8 provenance)
        db.add(MarketSnapshot(instrument=instrument, bid=bid, ask=ask, quote_time=t,
                              source="mt5-gateway", data_origin="demo", broker_server="Test-Demo"))  # fmt: skip
    db.flush()


def test_frozen_quotes_count_once_and_hours_are_profiled(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        friday_close = MONDAY - timedelta(days=3, hours=-12)
        quotes(db, [(friday_close, 2000.0, 2000.23)] * 500)  # a weekend of the same tick
        quotes(db, [(MONDAY + timedelta(seconds=10 * i), 2000.0, 2000.0 + s)
                    for i, s in enumerate([0.20, 0.30, 0.40, 0.30])])  # fmt: skip
        quotes(db, [(MONDAY + timedelta(hours=1), 2000.0, 1999.0)])  # ask < bid: invalid
        quotes(db, [(MONDAY, 1.1, 1.2)], instrument="EURUSD")
        data = costs.profile(db, "XAUUSD", server="Test-Demo")
    assert data["rows_read"] == 505 and data["repeated_ticks"] == 499 and data["invalid"] == 1
    assert data["samples"] == 5 and data["representative"] is False
    assert data["by_hour"]["08"]["n"] == 4 and data["by_hour"]["08"]["median"] == pytest.approx(
        0.30
    )
    assert data["by_hour"]["08"]["max"] == pytest.approx(0.40)
    assert data["by_hour"]["20"]["n"] == 1 and data["by_hour"]["20"]["median"] == pytest.approx(
        0.23
    )


def test_five_weekdays_make_a_profile_representative_and_storing_is_content_addressed(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    database = client.app.state.context.database  # type: ignore[attr-defined]
    now = datetime.now(UTC)
    with database.session() as db:
        start = now - timedelta(days=now.weekday() + 7)  # last week's Monday
        quotes(db, [(start + timedelta(days=d, minutes=m), 2000.0, 2000.3)
                    for d in range(5) for m in range(3)])  # fmt: skip
        db.add(BrokerAccount(label="gw", server="Test-Demo", login="1000001", account_kind="demo",
                             is_active=True, status="connected"))  # the profile's server  # fmt: skip
    live = client.get("/api/v1/factory/cost-profile", params={"instrument": "XAUUSD"}).json()
    assert live["representative"] is True and live["samples"] == 15 and live["days_window"] == 28
    first = client.post("/api/v1/factory/cost-profiles", json={"instrument": "XAUUSD"})
    second = client.post("/api/v1/factory/cost-profiles", json={"instrument": "XAUUSD"})
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]  # same data, same profile
    listed = client.get("/api/v1/factory/cost-profiles", params={"instrument": "XAUUSD"}).json()
    assert len(listed) == 1 and listed[0]["representative"] is True
    with database.session() as db:
        assert len(list(db.scalars(select(FactoryCostProfile)))) == 1
    assert (
        client.post("/api/v1/factory/cost-profiles", json={"instrument": "NOQUOTES"}).status_code
        == 422
    )

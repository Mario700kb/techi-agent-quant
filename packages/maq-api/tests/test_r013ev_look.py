"""R013 final readiness: the one-look runner of R013-EV on a SYNTHETIC store (never real span-E data)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.research.acquisition import clock
from maq_api.research.acquisition import parquet_store as pqs
from research_engine import r013ev_look as look

EVENT = datetime(2013, 6, 7, 12, 30, tzinfo=UTC)
SCEN = {"point": 0.01, "latency_ms": 250, "cancel_latency_ms": 1000, "slippage_points": 5,
        "commission_per_side_price": 0.035, "rebuild_ask_spread_points": 20,
        "event_spread_window": {"start_s": -60, "end_s": 120}, "event_spread_add_points": 50}  # fmt: skip


def synthetic_store(root: Path) -> dict[str, Any]:
    start = EVENT - timedelta(hours=3)
    ticks = []
    for i in range(int(4 * 3600 / 10)):
        t = start + timedelta(seconds=10 * i)
        bid = 1400 + (0.3 if i % 2 else 0.0) if t < EVENT else 1405 + 0.02 * (t - EVENT).total_seconds() / 10
        ticks.append(clock.NormTick(i + 1, "", t, bid, bid + 0.35, clock.OK, "new_york"))
    folder = root / "histdata" / "XAUUSD" / "2013-06" / "parquet"
    rec = pqs.write_ticks(folder / "XAUUSD_ticks_2013-06_histdata.parquet", ticks, metadata={})
    return {"partition": "2013-06", "filename": rec["filename"], "parquet_sha256": rec["sha256"]}


def protocol(part: dict[str, Any], **over: Any) -> dict[str, Any]:
    p = {"format": "techi-r013ev-protocol/1", "claim": "g4c-0001", "engine_sha256": look.engine_sha256(),
         "parameters": {"lead_s": 120, "atr_bars": 14, "bar_minutes": 5, "entry_k": 3.0, "sl_atr": 1.0, "tp_atr": 2.0,
                        "expiry_s": 300, "hold_s": 1800, "max_gap_s": 180},
         "events": [{"id": "nfp-2013-06-07", "utc": EVENT.isoformat(), "role": "primary"},
                    {"id": "ctl-nfp-2013-06-07", "utc": (EVENT - timedelta(hours=1)).isoformat(), "role": "control"}],
         "read_window": {"pre_s": 3 * 3600, "post_s": 2400},
         "dataset": {"source": "histdata", "symbol": "XAUUSD", "partitions": [part]},
         "cost_scenarios": {"base": {**SCEN, "event_spread_add_points": 0, "slippage_points": 2}, "stress": SCEN},
         "endpoint_scenario": "stress"}  # fmt: skip
    p.update(over)
    return p


def write(path: Path, body: dict[str, Any]) -> str:
    raw = json.dumps(body, sort_keys=True).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_the_look_needs_authorization_the_sealed_protocol_and_runs_once(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    part = synthetic_store(tmp_path / "store")
    sha = write(tmp_path / "p.json", protocol(part))
    out = tmp_path / "out" / "result.json"
    with pytest.raises(look.LookRefused, match="not_authorized"):
        look.run(tmp_path / "p.json", sha, tmp_path / "store", out)
    monkeypatch.setenv(look.ENV, "g4c-0001")
    with pytest.raises(look.LookRefused, match="protocol_changed"):
        look.run(tmp_path / "p.json", "0" * 64, tmp_path / "store", out)
    body = look.run(tmp_path / "p.json", sha, tmp_path / "store", out)
    assert body["evaluated"] == 1 and body["refused"] == [] and body["primary_events"] == 1
    assert len(body["control_sample"]) == 1  # the fixed null control is diagnostic, never in the endpoint sample
    ev = body["events"][0]["scenarios"]
    assert ev["stress"]["r"] < ev["base"]["r"]  # stress only worsens
    with pytest.raises(look.LookRefused, match="already_looked"):
        look.run(tmp_path / "p.json", sha, tmp_path / "store", out)


def test_reads_outside_e_changed_partitions_and_engines_are_refused(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setenv(look.ENV, "g4c-0001")
    part = synthetic_store(tmp_path / "store")
    late = protocol(part, events=[{"id": "x", "utc": "2017-11-30T23:50:00+00:00"}])
    with pytest.raises(look.LookRefused, match="outside_e"):
        look.run(tmp_path / "a.json", write(tmp_path / "a.json", late), tmp_path / "store", tmp_path / "o1.json")
    bad = protocol({**part, "parquet_sha256": "0" * 64})
    with pytest.raises(look.LookRefused, match="partition_changed"):
        look.run(tmp_path / "b.json", write(tmp_path / "b.json", bad), tmp_path / "store", tmp_path / "o2.json")
    eng = protocol(part, engine_sha256="1" * 64)
    with pytest.raises(look.LookRefused, match="engine_changed"):
        look.run(tmp_path / "c.json", write(tmp_path / "c.json", eng), tmp_path / "store", tmp_path / "o3.json")
    assert not any((tmp_path / n).exists() for n in ("o1.json", "o2.json", "o3.json"))


def test_the_frozen_protocol_and_claim_body_are_consistent_and_accepted(client: Any) -> None:
    from tests.auth_support import PASSWORD, fresh_code

    root = Path(__file__).resolve().parents[3] / "docs" / "evidence" / "r013ev"
    raw = (root / "R013_EV_PROTOCOL.json").read_bytes()
    proto = json.loads(raw)
    claim = json.loads((root / "R013_EV_CLAIM_BODY.json").read_text())
    assert claim["parameters_sha256"] == hashlib.sha256(raw).hexdigest()
    assert claim["strategy_version"] == proto["engine_sha256"] == look.engine_sha256()
    assert claim["cost_model_sha256"] == proto["cost_scenarios_sha256"]
    assert proto["parameters"]["entry_k"] == 0.5 and proto["endpoint_scenario"] == "stress"
    primary = [e for e in proto["events"] if e["role"] == "primary"]
    assert len(primary) == 253 and all("2010-01-01" <= e["utc"] < "2017-12-01" for e in proto["events"])
    assert len(proto["dataset"]["partitions"]) == 95
    made = client.post("/api/v1/research/confirmatory",
                       json={**claim, "password": PASSWORD, "code": fresh_code(client, client.operator.secret)})
    assert made.status_code == 201, made.text
    assert made.json()["status"] == "draft"  # a draft counts nothing

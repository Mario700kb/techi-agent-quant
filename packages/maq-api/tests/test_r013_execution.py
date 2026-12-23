"""v03.21.2: the one-time confirmatory execution workflow end to end on SYNTHETIC data and an isolated test database:
activation -> draft -> register -> approve -> preflight -> fresh authorization -> atomic consumption -> the REAL host
launcher (its docker run replaced by an in-process run of the frozen runner with the launcher's own mounts) -> the
worker's recording -> report; then every later attempt is refused, and worker / sandbox / API interruptions, races and
a restored database are handled. Never real span-E data, never the production ledgers."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import random
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import Operator
from maq_api.research import confirmatory as g4c
from maq_api.research import confirmatory_exec as cx
from maq_api.research.acquisition import clock
from maq_api.research.acquisition import parquet_store as pqs
from research_engine import r013ev_look as look
from tests.auth_support import PASSWORD, fresh_code

ROOT = Path(__file__).resolve().parents[3]
API = "/api/v1/research/confirmatory"
IMAGE = "sha256:" + "e" * 64
SCEN = {"point": 0.01, "latency_ms": 250, "cancel_latency_ms": 1000, "slippage_points": 5,
        "commission_per_side_price": 0.035, "rebuild_ask_spread_points": 20,
        "event_spread_window": {"start_s": -60, "end_s": 120}, "event_spread_add_points": 50}  # fmt: skip
N_EVENTS = 210


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def _actor(client: TestClient) -> str:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        return str(db.scalars(select(Operator.id).where(Operator.username == "operator")).one())


# ------------------------------------------------------------------ the synthetic world
def _events() -> list[datetime]:
    start = datetime(2013, 6, 1, 3, 0, tzinfo=UTC)
    return [start + timedelta(hours=4 * i) for i in range(N_EVENTS)]


def synthetic_store(root: Path) -> list[dict[str, Any]]:
    """Two synthetic months of 30 s ticks inside the read windows only, with a breakout after every event."""
    rng = random.Random(20261214)
    by_month: dict[str, list[clock.NormTick]] = {}
    i = 0
    for e in _events():
        price = 1400.0 + rng.gauss(0, 5)
        t = e - timedelta(seconds=7200)
        while t <= e + timedelta(seconds=2400):
            price += (0.08 if e <= t < e + timedelta(seconds=1500) else 0.0) + rng.gauss(0, 0.05)
            i += 1
            by_month.setdefault(t.strftime("%Y-%m"), []).append(
                clock.NormTick(
                    i, "", t, round(price, 2), round(price + 0.3, 2), clock.OK, "new_york"
                )
            )
            t += timedelta(seconds=30)
    parts = []
    for month, ticks in sorted(by_month.items()):
        folder = root / "histdata" / "XAUUSD" / month / "parquet"
        rec = pqs.write_ticks(folder / f"XAUUSD_ticks_{month}_histdata.parquet", ticks, metadata={})
        parts.append(
            {
                "partition": month,
                "filename": rec["filename"],
                "parquet_sha256": rec["sha256"],
                "rows": len(ticks),
            }
        )
    return parts


def synthetic_protocol(parts: list[dict[str, Any]], claim: str = "g4c-0001") -> bytes:
    events = []
    for k, e in enumerate(_events()):
        if k % 2 == 0:
            events.append({"id": f"ev-{k}", "utc": e.isoformat(), "role": "primary", "kind": "NFP"})
        else:
            events.append(
                {"id": f"ctl-{k}", "utc": e.isoformat(), "role": "control", "kind": "NFP"}
            )
    costs = {"base": {**SCEN, "event_spread_add_points": 0, "slippage_points": 2}, "stress": SCEN}
    proto = {"format": "techi-r013ev-protocol/1", "claim": claim, "engine_sha256": look.engine_sha256(),
             "parameters": {"lead_s": 120, "atr_bars": 14, "bar_minutes": 5, "entry_k": 0.5, "sl_atr": 1.0,
                            "tp_atr": 2.0, "expiry_s": 300, "hold_s": 1800, "max_gap_s": 180},
             "events": events, "read_window": {"pre_s": 7200, "post_s": 2400},
             "dataset": {"source": "histdata", "symbol": "XAUUSD", "dataset_id": "tds-synthetic000001",
                         "partitions": parts},
             "cost_scenarios": costs,
             "cost_scenarios_sha256": hashlib.sha256(json.dumps(costs, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
             "endpoint_scenario": "stress",
             "endpoint": {"statistic": "mean_r_per_event", "direction": "positive", "min_t": 50},
             "statistics": {"alpha": g4c.alpha_for_family(1), "family_index_expected": 1, "family_size": 1,
                            "n_conf_after_approval": 1, "dsr_threshold": 0.95}}  # fmt: skip
    return json.dumps(proto, sort_keys=True).encode()


def claim_body(raw: bytes, *, min_t: int = 100) -> dict[str, Any]:
    proto = json.loads(raw)
    return {"hypothesis": "Synthetic: a scheduled release starts a directional move that a pre-placed OCO captures.",
            "family": "r013-ev", "mechanism": "synthetic OCO event breakout",
            "strategy_version": proto["engine_sha256"], "parameters_sha256": hashlib.sha256(raw).hexdigest(),
            "cost_model_sha256": proto["cost_scenarios_sha256"],
            "primary_endpoint": {"statistic": "mean_r_per_event", "direction": "positive", "min_t": min_t},
            "horizons": {"lookback_sessions": 1, "holding_sessions": 0.1},
            "windows": [{"start": "2010-01-01T00:00:00+00:00", "end": "2017-12-01T00:00:00+00:00"}],
            "null_controls": [{"id": "previous-business-day", "fixed": True, "influences_selection": False,
                               "acceptance_route": False}],
            "data": {"source": "histdata", "dataset_id": proto["dataset"]["dataset_id"]}}  # fmt: skip


def load_launcher() -> Any:
    loader = importlib.machinery.SourceFileLoader(
        "techi_launcher_r013", str(ROOT / "deploy/host/techi-research-launcher")
    )
    spec = importlib.util.spec_from_loader("techi_launcher_r013", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class FakeDocker:
    """The launcher's `docker run`, executed in process: the frozen runner with ONLY the launcher's read-only mounts
    (symlinked into a private /store), its env and its argv. ``mode``: run | fail | crash."""

    def __init__(self, base: Path, mode: str = "run") -> None:
        self.base, self.mode, self.calls = base, mode, []

    def __call__(self, argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        assert (
            argv[:3] == ["docker", "run", "--rm"]
            and "--network" in argv
            and argv[argv.index("--network") + 1] == "none"
        )
        assert "--read-only" in argv and argv[argv.index("--cap-drop") + 1] == "ALL"
        if self.mode == "fail":
            return subprocess.CompletedProcess(argv, 1, "", "synthetic sandbox failure")
        mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
        inputs = next(m.split(":")[0] for m in mounts if m.endswith(":/in:ro"))
        output = next(m.split(":")[0] for m in mounts if m.endswith(":/out:rw"))
        store = self.base / f"container-{len(self.calls)}" / "store"
        for m in mounts:
            host, target, mode = m.split(":")
            if target.startswith("/store/"):
                assert mode == "ro"
                link = store / target.removeprefix("/store/")
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(host)
        env = argv[argv.index("-e") + 1]
        name, value = env.split("=", 1)
        old = os.environ.get(name)
        os.environ[name] = value
        try:
            args = argv[argv.index("research_engine.r013ev_look") + 1 :]
            args = [a.replace("/in/", inputs + "/").replace("/out/", output + "/") if a.startswith(("/in/", "/out/"))
                    else (str(store) if a == "/store" else a) for a in args]  # fmt: skip
            if self.mode == "crash":
                return subprocess.CompletedProcess(argv, 137, "", "killed")
            rc = look.main(args)
        finally:
            os.environ.pop(name) if old is None else os.environ.__setitem__(name, old)
        return subprocess.CompletedProcess(argv, rc, "", "")


@pytest.fixture
def world(tmp_path: Path) -> dict[str, Any]:
    base = tmp_path.resolve()
    store = base / "acq"
    parts = synthetic_store(store)
    raw = synthetic_protocol(parts)
    for d in ("work", "launch/requests", "launch/results", "register", "evidence"):
        (base / d).mkdir(parents=True)
    launcher = load_launcher()
    cfg = launcher.check_config({"image": IMAGE, "uid": os.getuid(), "work_root": str(base / "work"),
                                 "requests": str(base / "launch/requests"), "results": str(base / "launch/results"),
                                 "limits": {"cpus": 2, "memory_mb": 3072, "pids": 64, "wall_seconds": 900,
                                            "cpu_seconds": 900},
                                 "confirmatory": {"store_root": str(store), "register": str(base / "register")}})  # fmt: skip
    cx.use_test_protocols({hashlib.sha256(raw).hexdigest(): raw})
    yield {
        "base": base,
        "store": store,
        "part": parts[0],
        "raw": raw,
        "launcher": launcher,
        "cfg": cfg,
        "sha": hashlib.sha256(raw).hexdigest(),
    }
    cx.use_test_protocols(None)


def host_run(world: dict[str, Any], docker: FakeDocker, *, clock: Any = None) -> cx.HostRun:
    host = cx.HostRun(launch_dir=world["base"] / "launch", work_root=world["base"] / "work",
                      register_dir=world["base"] / "register", evidence_dir=world["base"] / "evidence",
                      image=IMAGE, worker="test-worker", sleep=lambda _s: None, clock=clock)  # fmt: skip
    original = host.write_request

    def write_and_process(name: str, inputs: Path, output: Path) -> None:
        original(name, inputs, output)
        world["launcher"].process(
            world["cfg"], world["base"] / "launch/requests" / f"{name}.json", run=docker
        )

    host.write_request = write_and_process  # type: ignore[method-assign]
    return host


def approved_claim(client: TestClient, world: dict[str, Any], **body_over: Any) -> str:
    assert (
        client.post(f"{API}/activation", json={"action": "activate", **reauth(client)}).status_code
        == 201
    )
    made = client.post(API, json={**claim_body(world["raw"]), **body_over, **reauth(client)})
    assert made.status_code == 201, made.text
    key = made.json()["key"]
    assert key == "g4c-0001"
    for action in ("register", "approve"):
        assert (
            client.post(
                f"{API}/{key}/actions", json={"action": action, **reauth(client)}
            ).status_code
            == 201
        )
    return key


def publish(client: TestClient, world: dict[str, Any]) -> None:
    entries, error = cx.read_register(world["base"] / "register")
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        cx.publish_register(db, entries, error=error)


def execute(client: TestClient, key: str, view: dict[str, Any], **over: Any) -> Any:
    return client.post(f"{API}/{key}/look", json={**view["confirm"], "acknowledge_irreversible": True,
                                                     **reauth(client), **over})  # fmt: skip


def database(client: TestClient) -> Any:
    return client.app.state.context.database  # type: ignore[attr-defined]


# ------------------------------------------------------------------ the frozen artifacts
def test_the_packaged_protocol_and_claim_body_are_the_frozen_bytes() -> None:
    sha = "f93919b8ee84e678c6eec4f9d9880cb8a03ee67d19f1bc2795939c6c827df930"
    raw = cx.protocol_bytes(sha)
    assert raw == (ROOT / "docs/evidence/r013ev/R013_EV_PROTOCOL.json").read_bytes()
    proto = json.loads(raw)
    body = cx.frozen_claim_body()
    assert body == json.loads((ROOT / "docs/evidence/r013ev/R013_EV_CLAIM_BODY.json").read_bytes())
    assert (
        proto["engine_sha256"]
        == body["strategy_version"]
        == look.engine_sha256()
        == ("5b6c3ed934add6656479f6433bc04a0d49b33f5f3c3ad879285c52ac00be35a7")
    )
    assert cx.cost_sha256(proto) == proto["cost_scenarios_sha256"] == body["cost_model_sha256"]
    s = cx.summary(proto, sha)
    assert (s["primary_events"], s["control_events"], s["partitions"]) == (253, 253, 95)
    assert (s["first_partition"], s["last_partition"]) == ("2010-01", "2017-11")
    assert proto["statistics"]["alpha"] == pytest.approx(0.0303963551, abs=1e-10)
    assert proto["statistics"]["dsr_threshold"] == 0.95 and proto["endpoint_scenario"] == "stress"
    assert cx.protocol_bytes("0" * 64) is None


def test_the_frozen_route_offers_the_draft_without_creating_it(client: TestClient) -> None:
    got = client.get(f"{API}/frozen").json()
    assert (
        got["claim_body_sha256"] == cx.FROZEN_CLAIM_BODY_SHA256
        and got["protocol"]["primary_events"] == 253
    )
    assert client.get(API).json()["claims"] == []  # nothing was created


# ------------------------------------------------------------------ the end-to-end workflow
def test_the_whole_workflow_runs_once_records_and_refuses_every_later_attempt(client: TestClient,
                                                                             world: dict[str, Any]) -> None:  # fmt: skip
    key = approved_claim(client, world)
    view = client.get(f"{API}/{key}/look-preflight").json()
    assert view["ready"] is False and {c["id"] for c in view["checks"] if not c["ok"]} == {
        "host_register"
    }
    publish(client, world)
    view = client.get(f"{API}/{key}/look-preflight").json()
    assert view["ready"] is True, [c for c in view["checks"] if not c["ok"]]
    assert view["protocol"]["primary_events"] == N_EVENTS // 2 and "IRREVERSIBLE" in view["warning"]
    assert client.get(API).json()["ledger"]["n_conf"] == 1

    # the authorization: fresh credentials, the exact identities, the acknowledgement
    windowed = client.post(
        f"{API}/{key}/look", json={**view["confirm"], "acknowledge_irreversible": True}
    )
    assert windowed.status_code == 403 and windowed.json()["error"] == "fresh_reauth_required"
    wrong = execute(client, key, view, engine_sha256="0" * 64)
    assert wrong.status_code == 422 and wrong.json()["error"] == "confirmation_mismatch"
    unack = execute(client, key, view, acknowledge_irreversible=False)
    assert unack.status_code == 422 and unack.json()["error"] == "not_acknowledged"
    assert (
        client.get(API).json()["claims"][0]["status"] == "approved"
    )  # nothing consumed by the refusals
    ok = execute(client, key, view)
    assert ok.status_code == 201, ok.text
    claim = ok.json()
    assert claim["status"] == "looking" and claim["execution"]["phase"] == "authorized"
    # a double click, a refresh, an API retry: refused, nothing changes
    again = execute(client, key, view)
    assert again.status_code == 409 and again.json()["error"] == "preflight_failed"

    docker = FakeDocker(world["base"])
    events = cx.worker_tick(database(client), host_run(world, docker))
    assert any("launched" in e for e in events) and any("recorded" in e for e in events), events
    assert len(docker.calls) == 1
    argv = docker.calls[0]
    assert (
        argv[argv.index("--ulimit") + 1] == "cpu=3600:3600"
        and "MAQ_CONFIRMATORY_LOOK_AUTHORIZED=g4c-0001" in argv
    )
    assert (
        sum(1 for a in argv if a.startswith(str(world["store"]))) == 2
    )  # exactly the protocol's partitions

    claim = client.get(API).json()["claims"][0]
    assert claim["status"] == "evaluated" and claim["verdict"] in ("pass", "fail"), claim.get(
        "failure"
    )
    assert (
        claim["execution"]["phase"] == "recorded"
        and claim["execution"]["launcher"]["returncode"] == 0
    )
    assert claim["result"]["binding"] is True and claim["result"]["n_conf"] == 1
    assert (
        claim["evidence"]["sha256"]
        and (world["base"] / "evidence" / claim["evidence"]["file"]).is_file()
    )
    report = client.get(f"{API}/{key}/report", params={})
    assert report.status_code == 200
    led = client.get(API).json()["ledger"]
    assert led["n_conf"] == 1 and len(led["burned_windows"]) == 1

    # every later attempt: the API, the worker, the launcher
    view = client.get(f"{API}/{key}/look-preflight").json()
    assert not view["ready"] and {"claim_approved", "not_consumed", "host_register"} <= {
        c["id"] for c in view["checks"] if not c["ok"]
    }
    assert execute(client, key, view).status_code == 409
    assert cx.worker_tick(database(client), host_run(world, docker)) == []
    assert len(docker.calls) == 1
    entries, _ = cx.read_register(world["base"] / "register")
    assert (
        len(entries) == 1
        and entries[0]["claim"] == key
        and entries[0]["protocol_sha256"] == world["sha"]
    )


def test_the_report_route_serves_the_verified_sealed_result(make_client: Any, world: dict[str, Any],
                                                            tmp_path: Path) -> None:  # fmt: skip
    client = make_client(research_evidence_dir=world["base"] / "evidence")
    key = approved_claim(client, world)
    publish(client, world)
    view = client.get(f"{API}/{key}/look-preflight").json()
    assert execute(client, key, view).status_code == 201
    cx.worker_tick(database(client), host_run(world, FakeDocker(world["base"])))
    body = client.get(f"{API}/{key}/report").json()
    assert body["result_file_verified"] is True and body["result_file"]["claim"] == key
    assert body["claim"]["verdict"] in ("pass", "fail") and "not a qualification" in body["notice"]


def test_the_recorded_look_reads_the_same_after_the_span_becomes_development_data(
    make_client: Any, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """OD-DATA-4: releasing 2010-2017 changes no recorded claim, verdict, report or N_conf."""
    from maq_api.research import spans

    client = make_client(research_evidence_dir=world["base"] / "evidence")
    key = approved_claim(client, world)
    publish(client, world)
    view = client.get(f"{API}/{key}/look-preflight").json()
    assert execute(client, key, view).status_code == 201
    cx.worker_tick(database(client), host_run(world, FakeDocker(world["base"])))
    report, listing = client.get(f"{API}/{key}/report").json(), client.get(API).json()
    monkeypatch.setattr(spans, "DEVELOPMENT_2010_ACTIVATED", True)
    monkeypatch.setattr(spans, "SPANS", spans.DEVELOPMENT_2010_SPANS)
    after = spans.register_of(spans.DEVELOPMENT_2010_SPANS)["sha256"]
    monkeypatch.setattr(spans, "REGISTER_SHA256", after)
    assert client.get(f"{API}/{key}/report").json() == report
    now = client.get(API).json()
    assert now["claims"] == listing["claims"] and now["ledger"] == listing["ledger"]
    assert now["ledger"]["n_conf"] == 1


# ------------------------------------------------------------------ failures: counted, recorded, never retried
def test_a_sandbox_failure_is_recorded_counted_and_never_retried(
    client: TestClient, world: dict[str, Any]
) -> None:
    key = approved_claim(client, world)
    publish(client, world)
    assert execute(client, key, client.get(f"{API}/{key}/look-preflight").json()).status_code == 201
    docker = FakeDocker(world["base"], mode="fail")
    cx.worker_tick(database(client), host_run(world, docker))
    claim = client.get(API).json()["claims"][0]
    assert claim["status"] == "failed" and claim["verdict"] == "failed_technical"
    assert "sandbox returncode 1" in claim["failure"]
    assert client.get(API).json()["ledger"]["n_conf"] == 1
    cx.worker_tick(database(client), host_run(world, docker))
    assert len(docker.calls) == 1  # never relaunched
    assert len(cx.read_register(world["base"] / "register")[0]) == 1  # E stays consumed


def test_a_launcher_refusal_is_a_technical_failure_without_consumption(client: TestClient,
                                                                       world: dict[str, Any]) -> None:  # fmt: skip
    key = approved_claim(client, world)
    publish(client, world)
    assert execute(client, key, client.get(f"{API}/{key}/look-preflight").json()).status_code == 201
    part = (
        world["store"]
        / "histdata/XAUUSD"
        / world["part"]["partition"]
        / "parquet"
        / world["part"]["filename"]
    )
    os.chmod(part, 0o640)
    part.write_bytes(part.read_bytes() + b"x")  # the partition changed after the freeze
    docker = FakeDocker(world["base"])
    cx.worker_tick(database(client), host_run(world, docker))
    claim = client.get(API).json()["claims"][0]
    assert claim["status"] == "failed" and "launcher refused: partition_changed" in claim["failure"]
    assert docker.calls == [] and cx.read_register(world["base"] / "register")[0] == []


def test_a_worker_restart_after_the_launch_resumes_and_never_relaunches(client: TestClient,
                                                                        world: dict[str, Any]) -> None:  # fmt: skip
    key = approved_claim(client, world)
    publish(client, world)
    assert execute(client, key, client.get(f"{API}/{key}/look-preflight").json()).status_code == 201
    docker = FakeDocker(world["base"])
    host = host_run(world, docker)
    # the worker launches, the sandbox finishes, then the worker dies before recording
    with database(client).session() as db:
        content = {**g4c.latest(db, key)[1], "key": key}
    name, job_dir = cx._stage(host, key, content["execution"], world["raw"])
    with database(client).session() as db:
        cx.mark_launched(db, key, name=name, worker="test-worker", job_dir=str(job_dir))
    host.write_request(name, job_dir / "in", job_dir / "out")
    assert client.get(API).json()["claims"][0]["execution"]["phase"] == "launched"
    events = cx.worker_tick(database(client), host_run(world, docker))  # the restarted worker
    assert any("resumes" in e for e in events) and len(docker.calls) == 1
    claim = client.get(API).json()["claims"][0]
    assert claim["status"] == "evaluated" and claim["execution"]["launch_name"] == name


def test_a_launch_that_never_answers_ends_interrupted_after_the_deadline(client: TestClient,
                                                                         world: dict[str, Any]) -> None:  # fmt: skip
    key = approved_claim(client, world)
    publish(client, world)
    assert execute(client, key, client.get(f"{API}/{key}/look-preflight").json()).status_code == 201
    now = [1_000_000.0]
    host = host_run(world, FakeDocker(world["base"]), clock=lambda: now[0])
    host.write_request = lambda *_a: now.__setitem__(0, now[0] + 10_000)  # type: ignore[method-assign]
    cx.worker_tick(database(client), host)
    claim = client.get(API).json()["claims"][0]
    assert claim["status"] == "failed" and claim["failure"].startswith("interrupted")
    assert client.get(API).json()["ledger"]["n_conf"] == 1


@pytest.mark.skipif(not os.environ.get("MAQ_TEST_POSTGRES_URL"),
                    reason="transaction atomicity is a PostgreSQL property (pysqlite commits a SAVEPOINT released "
                           "outside BEGIN); set MAQ_TEST_POSTGRES_URL")  # fmt: skip
def test_an_api_interruption_before_commit_consumes_nothing(make_client: Any, world: dict[str, Any],
                                                            monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    client = make_client(
        database_url=os.environ["MAQ_TEST_POSTGRES_URL"]
    )  # a fresh, empty *_test database
    key = approved_claim(client, world)
    publish(client, world)
    view = client.get(f"{API}/{key}/look-preflight").json()

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("process killed mid-request")

    monkeypatch.setattr(cx.audit, "append", boom)
    with pytest.raises(RuntimeError), database(client).session() as db:
        cx.authorize(db, _actor(client), key, view["confirm"], fresh_reauth=True, acknowledged=True,
                     global_ledger={"status": "complete", "n_sel": 0, "n_raw": 0})  # fmt: skip
    monkeypatch.undo()
    claim = client.get(API).json()["claims"][0]
    assert claim["status"] == "approved" and not claim.get("look_claimed_at")


def test_racing_authorizations_conflict_on_the_claim_version(client: TestClient, world: dict[str, Any],
                                                             monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    key = approved_claim(client, world)
    publish(client, world)
    view = client.get(f"{API}/{key}/look-preflight").json()
    with database(client).session() as db:
        stale = g4c.latest(db, key)
    assert execute(client, key, view).status_code == 201
    # the second request read the claim before the first committed: its write conflicts
    monkeypatch.setattr(g4c, "latest", lambda _s, _k: (stale[0], dict(stale[1])))
    with pytest.raises(g4c.ConfirmatoryError) as raised, database(client).session() as db:
        g4c.claim_look(db, _actor(client), key, execution={"phase": "authorized"})
    assert raised.value.status == 409


def test_a_restored_database_cannot_consume_the_span_again(
    make_client: Any, world: dict[str, Any]
) -> None:
    first = make_client()
    key = approved_claim(first, world)
    publish(first, world)
    assert execute(first, key, first.get(f"{API}/{key}/look-preflight").json()).status_code == 201
    cx.worker_tick(database(first), host_run(world, FakeDocker(world["base"])))
    # a database restored from before the look: a fresh database, the same protocol, the same host register
    second = make_client(database_url=f"sqlite:///{world['base'] / 'restored.db'}")
    key2 = approved_claim(second, world)
    publish(second, world)
    view = second.get(f"{API}/{key2}/look-preflight").json()
    reg = next(c for c in view["checks"] if c["id"] == "host_register")
    assert reg["ok"] is False and "consumed on the host" in reg["detail"] and not view["ready"]
    assert execute(second, key2, view).status_code == 409
    # even a claim that reached `looking` some other way is never launched again
    with database(second).session() as db:
        g4c.claim_look(
            db,
            _actor(second),
            key2,
            execution={
                "format": cx.FORMAT,
                "phase": "authorized",
                "execution_id": "a" * 24,
                "protocol_sha256": world["sha"],
            },
        )
    docker = FakeDocker(world["base"])
    cx.worker_tick(database(second), host_run(world, docker))
    assert docker.calls == []
    claim = second.get(API).json()["claims"][0]
    assert claim["status"] == "failed" and "consumed before" in claim["failure"]


def test_the_launcher_refuses_a_second_consumption_whatever_the_database_says(
    world: dict[str, Any],
) -> None:
    launcher, cfg = world["launcher"], world["cfg"]
    docker = FakeDocker(world["base"])
    for n in range(2):
        job = world["base"] / "work" / f"j{n}"
        (job / "in").mkdir(parents=True)
        (job / "out").mkdir()
        (job / "in" / "job.json").write_text(
            json.dumps(
                {
                    "format": "techi-confirm-look-job/1",
                    "claim": "g4c-0001",
                    "protocol_sha256": world["sha"],
                    "execution_id": "b" * 24,
                }
            )
        )
        (job / "in" / "protocol.json").write_bytes(world["raw"])
        name = f"techi-research-{'c' * 12}-{n:08x}"
        req = world["base"] / "launch/requests" / f"{name}.json"
        req.write_text(
            json.dumps(
                {
                    "format": "techi-research-launch/1",
                    "name": name,
                    "inputs": str(job / "in"),
                    "output": str(job / "out"),
                    "image": IMAGE,
                    "kind": "confirmatory_look",
                }
            )
        )
        body = launcher.process(cfg, req, run=docker)
        assert (body.get("refused") is None) if n == 0 else (body["refused"] == "already_consumed")
    assert len(docker.calls) == 1


def test_inconclusive_and_mismatched_results_are_failures_that_stay_counted(client: TestClient,
                                                                            world: dict[str, Any]) -> None:  # fmt: skip
    key = approved_claim(client, world)
    publish(client, world)
    assert execute(client, key, client.get(f"{API}/{key}/look-preflight").json()).status_code == 201
    proto = json.loads(world["raw"])
    primary = sum(1 for e in proto["events"] if e["role"] == "primary")
    body = {"format": cx.RESULT_FORMAT, "claim": key, "protocol_sha256": world["sha"],
            "engine_sha256": proto["engine_sha256"], "endpoint_scenario": "stress",
            "events": [{}] * len(proto["events"]), "sample": [0.1] * 10, "evaluated": 10,
            "primary_events": primary, "control_sample": [],
            "refused": [{"event": f"x{i}", "reason": "gap"} for i in range(primary - 10)]}  # fmt: skip
    body["digest"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    with database(client).session() as db:
        out = cx.record(db, key, body=body, failure=None, evidence=None, launch=None)
    assert out["status"] == "failed" and out["verdict"] == "inconclusive"
    assert client.get(API).json()["ledger"]["n_conf"] == 1
    tampered = {**body, "evaluated": 11}
    assert cx.check_result({"key": key, "parameters_sha256": world["sha"], "strategy_version": proto["engine_sha256"]},
                           proto, tampered)  # fmt: skip

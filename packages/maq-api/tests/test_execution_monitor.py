"""v03.22.0 U1/U2/U4: the unified execution monitor, the sealed-result summary, the program and data-governance
views and the launcher's cgroup telemetry (synthetic jobs and stores only; never market data)."""

from __future__ import annotations

import importlib.util
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from maq_api.db.models import ResearchJob
from maq_api.research import confirmatory_exec as cx
from maq_api.research import executions as ex

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location(
    "r013_helpers", Path(__file__).with_name("test_r013_execution.py")
)
assert _spec is not None and _spec.loader is not None
r013 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r013)
world = r013.world  # the synthetic store + launcher fixture
NOW = datetime(2026, 12, 15, 1, 0, tzinfo=UTC)


# ------------------------------------------------------------------ state mapping (pure)
def test_job_states_running_stale_queued_and_finished() -> None:
    assert ex.job_state("queued", None, NOW) == "queued"
    assert ex.job_state("leased", NOW + timedelta(minutes=5), NOW) == "running"
    assert (
        ex.job_state("leased", NOW - timedelta(seconds=1), NOW) == "stale"
    )  # the worker died: never "running"
    assert (
        ex.job_state("succeeded", None, NOW) == "completed"
        and ex.job_state("failed", None, NOW) == "failed"
    )
    assert ex.job_state("weird", None, NOW) == "stale"


def test_technical_outcome_and_financial_verdict_never_merge() -> None:
    done = ex.claim_state(
        {"status": "evaluated", "verdict": "fail", "execution": {"phase": "recorded"}}
    )
    assert done == (
        "completed",
        "recorded",
        "completed",
        "fail",
    )  # technically complete, financially FAIL
    broke = ex.claim_state(
        {"status": "failed", "verdict": "failed_technical", "failure": "sandbox returncode 1"}
    )
    assert (
        broke[0] == "failed" and broke[2] == "failed" and broke[3] is None
    )  # never a rejected hypothesis
    assert (
        ex.claim_state(
            {"status": "failed", "verdict": "failed_technical", "failure": "interrupted: x"}
        )[0]
        == "interrupted"
    )
    assert ex.claim_state({"status": "failed", "verdict": "inconclusive"})[:4] == (
        "inconclusive",
        "recorded",
        "completed",
        "inconclusive",
    )
    assert (
        ex.claim_state({"status": "looking", "execution": {"phase": "authorized"}})[0]
        == "preparing"
    )
    assert ex.claim_state({"status": "looking", "execution": {"phase": "launched"}})[0] == "running"
    assert ex.claim_state({"status": "approved"})[0] == "awaiting_approval"
    assert ex.campaign_state("completed", "NO_QUALIFIED_CANDIDATE", "complete") == (
        "completed",
        "completed",
        "no_qualified_candidate",
    )
    assert ex.campaign_state("completed", "INCONCLUSIVE", "incomplete")[0] == "inconclusive"
    assert (
        ex.campaign_state("completed", "CANDIDATES", "complete")[2] == "development_candidates"
    )  # never "qualified"
    assert ex.analysis_state("awaiting_confirmation", NOW - timedelta(days=1), NOW) == "stale"
    assert ex.analysis_state("running", None, NOW) == "running"


# ------------------------------------------------------------------ the API
def test_monitor_routes_need_a_session_and_show_queued_running_and_stale_jobs(
    make_client: Any,
) -> None:
    anon = make_client(authenticated=False)
    for path in (
        "/api/v1/monitor",
        "/api/v1/monitor/active",
        "/api/v1/research/program-summary",
        "/api/v1/research/data-governance",
        "/api/v1/research/confirmatory/g4c-0001/result-summary",
    ):
        assert anon.get(path).status_code == 401, path
    client = make_client()
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        now = datetime.now(UTC)
        for i, (state, lease) in enumerate(
            (
                ("queued", None),
                ("queued", None),
                ("leased", now + timedelta(minutes=20)),
                ("leased", now - timedelta(minutes=1)),
            )
        ):
            db.add(ResearchJob(id=f"{i:x}" * 12, kind="backtest", spec={"kind": "backtest"}, spec_sha256=f"{i}" * 64,
                               state=state, lease_owner="w1" if lease else None, lease_expires_at=lease,
                               created_at=now - timedelta(minutes=10 - i)))  # fmt: skip
    body = client.get("/api/v1/monitor").json()
    jobs = [i for i in body["items"] if i["type"] == "backtest_job"]
    assert [j["state"] for j in jobs] == ["queued", "queued", "running", "stale"]
    assert [j["queue_position"] for j in jobs[:2]] == [1, 2] and jobs[0]["wait_reason"]
    assert (
        jobs[2]["telemetry"] is None and jobs[2]["progress"] is None
    )  # not recorded = not available
    assert body["active"] == 3 and body["counts"]["stale"] >= 1
    assert body["ai_schedule"]["enabled"] in (True, False)
    active = client.get("/api/v1/monitor/active").json()
    assert active["jobs_queued"] == 2 and active["jobs_running"] == 2


def test_telemetry_is_live_while_sampled_and_stale_after(client: TestClient) -> None:
    name = "techi-research-" + "a" * 12 + "-00000001"
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        db.add(ResearchJob(id="a" * 32, kind="backtest", spec={"kind": "backtest"}, spec_sha256="9" * 64, state="leased",
                           lease_owner="w", lease_expires_at=datetime.now(UTC) + timedelta(minutes=20)))  # fmt: skip
        ex.publish_live(
            db,
            {
                "name": name,
                "kind": "backtest",
                "sampled_at": datetime.now(UTC).isoformat(),
                "memory_current_bytes": 900,
                "memory_peak_bytes": 1200,
                "cpu_usec": 5,
                "secret": "x",
            },
        )
    job = next(i for i in client.get("/api/v1/monitor").json()["items"] if i["ref"] == "a" * 32)
    assert (
        job["telemetry"]["live"]
        and not job["telemetry"]["stale"]
        and job["telemetry"]["memory_peak_bytes"] == 1200
    )
    assert "secret" not in job["telemetry"]  # closed key set
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        ex.publish_live(
            db, {"name": name, "sampled_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat()}
        )
    job = next(i for i in client.get("/api/v1/monitor").json()["items"] if i["ref"] == "a" * 32)
    assert job["telemetry"]["stale"] is True
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        ex.record_finished(
            db, {"name": name, "returncode": 0, "duration_s": 12.5, "memory_peak_bytes": 1300}
        )
    body = client.get("/api/v1/monitor").json()
    assert body["worker"]["sandbox"] is None and body["recent_sandboxes"][0]["duration_s"] == 12.5


# ------------------------------------------------------------------ the sealed result and the confirmatory view
def test_a_recorded_look_shows_technical_pass_financial_verdict_summary_and_burned_e(make_client: Any,
                                                                                     world: dict[str, Any]) -> None:  # fmt: skip
    client = make_client(research_evidence_dir=world["base"] / "evidence")
    key = r013.approved_claim(client, world)
    assert (
        client.get(f"/api/v1/research/confirmatory/{key}/result-summary").status_code == 409
    )  # nothing sealed yet
    r013.publish(client, world)
    view = client.get(f"/api/v1/research/confirmatory/{key}/look-preflight").json()
    assert r013.execute(client, key, view).status_code == 201
    claim = next(
        i for i in client.get("/api/v1/monitor").json()["items"] if i["id"] == f"claim:{key}"
    )
    assert (
        claim["state"] == "preparing"
        and claim["financial_verdict"] is None
        and claim["irreversible"]
    )
    cx.worker_tick(r013.database(client), r013.host_run(world, r013.FakeDocker(world["base"])))
    claim = next(
        i for i in client.get("/api/v1/monitor").json()["items"] if i["id"] == f"claim:{key}"
    )
    assert claim["state"] == "completed" and claim["technical_outcome"] == "completed"
    assert claim["financial_verdict"] in ("pass", "fail") and claim["finished_at"]
    s = client.get(f"/api/v1/research/confirmatory/{key}/result-summary").json()
    assert s["evaluated"] == s["scenarios"]["primary"]["stress"]["n"] == 105
    assert (
        set(s["scenarios"]["primary"]) == {"base", "stress"}
        and s["by_kind"]
        and s["by_year"]["2013"]["n"] == 105
    )
    assert s["evidence"]["sha256"] and "MODELED" in s["notice"]
    gov = client.get("/api/v1/research/data-governance").json()
    e = next(r for r in gov["spans"] if r["class"] == "E")
    assert e["status"] == "consumed" and "g4c-0001" in e["exposure"]
    assert {r["class"] for r in gov["spans"]} >= {"D", "V", "C", "H", "E"}
    summary = client.get("/api/v1/research/program-summary").json()
    assert summary["confirmatory"]["n_conf"] == 1 and summary["qualified_strategies"] == 0
    assert [st["id"] for st in summary["stages"]][:2] == ["technical_success", "positive_backtest"]


def test_a_tampered_sealed_result_is_never_summarized(
    make_client: Any, world: dict[str, Any]
) -> None:
    client = make_client(research_evidence_dir=world["base"] / "evidence")
    key = r013.approved_claim(client, world)
    r013.publish(client, world)
    assert (
        r013.execute(
            client, key, client.get(f"/api/v1/research/confirmatory/{key}/look-preflight").json()
        ).status_code
        == 201
    )
    cx.worker_tick(r013.database(client), r013.host_run(world, r013.FakeDocker(world["base"])))
    sealed = next((world["base"] / "evidence" / "confirmatory").glob("*.json"))
    sealed.chmod(0o640)
    sealed.write_bytes(sealed.read_bytes() + b" ")
    got = client.get(f"/api/v1/research/confirmatory/{key}/result-summary")
    assert got.status_code == 409 and got.json()["error"] == "result_unavailable"
    assert client.get("/api/v1/research/confirmatory/g4c-9999/result-summary").status_code == 404
    assert client.get("/api/v1/research/confirmatory/..%2F..%2Fetc/result-summary").status_code in (
        404,
        422,
    )


# ------------------------------------------------------------------ the launcher's cgroup telemetry
def test_the_launcher_samples_the_cgroup_without_changing_the_run(tmp_path: Path) -> None:
    host = r013.load_launcher()
    cid = "c" * 64
    scope = tmp_path / f"docker-{cid}.scope"
    scope.mkdir()
    (scope / "memory.current").write_text("1048576\n")
    (scope / "memory.peak").write_text("2097152\n")
    (scope / "cpu.stat").write_text("usage_usec 4200\nuser_usec 4000\n")
    got = host.sample_cgroup(cid, root=str(tmp_path))
    assert got == {"memory_current_bytes": 1048576, "memory_peak_bytes": 2097152, "cpu_usec": 4200}
    assert host.sample_cgroup("d" * 64, root=str(tmp_path)) == {"memory_current_bytes": None, "memory_peak_bytes": None,
                                                                "cpu_usec": None}  # fmt: skip
    results = tmp_path / "results"
    results.mkdir()
    cfg = {"results": str(results), "uid": 0, "limits": {"memory_mb": 3072, "cpus": 2}}

    class Proc:
        returncode = 0
        calls = 0

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            Proc.calls += 1
            if Proc.calls == 1:
                raise subprocess.TimeoutExpired("docker", timeout or 0)
            return "", "done"

    seen: list[Any] = []
    rc, err, last = host.run_monitored(cfg, ["docker", "run"], "techi-research-x", "backtest", 900.0,
                                       popen=lambda *a, **k: Proc(), inspect=lambda: cid,
                                       sample=lambda c: seen.append(c) or host.sample_cgroup(c, root=str(tmp_path)))  # fmt: skip
    assert (rc, err) == (0, "done") and seen == [cid] and last["memory_peak_bytes"] == 2097152
    assert not list(results.glob(".*.live.json"))  # removed at the end


def test_the_header_indicator_works_in_a_fresh_process(tmp_path: Any) -> None:
    """v03.23.0: after an API restart nothing had registered the factor study kind yet and every page got a 500."""
    import subprocess
    import sys

    code = (
        "import maq_api.app\n"
        "from maq_api.db.session import Database\n"
        "from maq_api.research import executions\n"
        f"db = Database('sqlite:///{(tmp_path / 'fresh.db').as_posix()}')\n"
        "db.upgrade()\n"
        "with db.session() as session:\n"
        "    print(sorted(executions.active_summary(session)))\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr[-1500:]

"""AQ #38 (B14-B16): the display views of ``ledger_cache`` (``View``). SYNTHETIC rows only.

A view is a DISPLAY value: kept with the marks of every table its computation read (one snapshot), served while they
are unchanged, served marked ``stale`` while one background refresh runs after a change, never kept without marks
(SQLite) and never under pytest unless a test forces the cache. At most ``HEAVY_SLOTS`` heavy computations run at once;
a waiting request holds no pooled connection and is refused with 503 ``display_busy`` after its wait."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update

from maq_api.db.models import DashboardSetting, FactoryStrategyVersion, ResearchJob
from maq_api.db.session import Database
from maq_api.research import ledger_cache
from maq_api.routes import factory as factory_routes
from maq_api.routes import research_learning as rl

from .test_migrations_roundtrip import POSTGRES_URL, postgres_guard, reset_postgres
from .test_trial_accounting_v2 import _evidence, _factory

on_postgres = pytest.mark.skipif(not POSTGRES_URL, reason="set MAQ_TEST_POSTGRES_URL to run on PostgreSQL")


@pytest.fixture(autouse=True)
def _fresh_views(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(ledger_cache, "MARKS_SHARED_S", 0.0)  # every check reads the marks (one test shares them)
    ledger_cache.clear()
    yield
    ledger_cache.clear()


@pytest.fixture
def pg(make_client: Callable[..., TestClient]) -> Iterator[TestClient]:
    url = postgres_guard(str(POSTGRES_URL))
    reset_postgres(url)
    client = make_client(database_url=url, background_tasks=False)
    yield client
    ledger_cache.clear()
    client.app.state.context.database.engine.dispose()  # type: ignore[attr-defined]
    reset_postgres(url)


def _db(client: TestClient) -> Database:
    database: Database = client.app.state.context.database  # type: ignore[attr-defined]
    return database


def _jobs(session: Any) -> dict[str, Any]:
    return {"states": sorted(str(s) for s in session.scalars(select(ResearchJob.state)))}


def _job(session: Any, n: int) -> None:
    session.add(ResearchJob(kind="backtest", spec={"n": n}, spec_sha256=f"{n:064x}", state="queued"))


class Counted:
    """A build that counts its runs."""

    def __init__(self, build: Callable[[Any], dict[str, Any]]) -> None:
        self.build, self.runs = build, 0

    def __call__(self, session: Any) -> dict[str, Any]:
        self.runs += 1
        return self.build(session)


# --------------------------------------------------------------------------------------- without PostgreSQL
def test_off_under_pytest_unless_forced(client: TestClient) -> None:
    view, build = ledger_cache.View("t-off"), Counted(_jobs)
    with _db(client).session() as s:
        assert view.get(s, build) == ({"states": []}, "off")
        assert view.get(s, build)[1] == "off"
    assert build.runs == 2


def test_never_kept_without_marks(client: TestClient) -> None:
    """SQLite has no xmin: the forced cache computes every time and keeps nothing (as before this release)."""
    ledger_cache.clear(force=True)
    view, build = ledger_cache.View("t-sqlite"), Counted(_jobs)
    with _db(client).session() as s:
        assert view.get(s, build)[1] == "off"
        assert view.get(s, build)[1] == "off"
    assert build.runs == 2 and not view._entries


def test_heavy_slots_refuse_after_the_wait() -> None:
    with ledger_cache.heavy_turn(), ledger_cache.heavy_turn():
        started = time.monotonic()
        with pytest.raises(ledger_cache.DisplayBusy), ledger_cache.heavy_turn(wait=0.05):
            pass
        assert time.monotonic() - started < 2
    with ledger_cache.heavy_turn():  # released again
        pass


def test_a_long_view_leaves_a_slot_to_the_short_ones() -> None:
    """The research record and the campaign views take at most one heavy slot together."""
    first, second = ledger_cache.View("t-long-1", long=True), ledger_cache.View("t-long-2", long=True)
    with first._slot(1.0), ledger_cache.heavy_turn():
        with pytest.raises(ledger_cache.DisplayBusy), second._slot(0.05):
            pass
        with ledger_cache.heavy_turn(wait=0.05):  # a short view still finds the other slot
            pass
    with second._slot(0.05):
        pass


def test_busy_is_a_clean_503(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def busy(*_a: Any, **_k: Any) -> Any:
        raise ledger_cache.DisplayBusy("every heavy display slot is taken")

    monkeypatch.setattr(factory_routes.MANAGER_VIEW, "get", busy)
    response = client.get("/api/v1/factory/manager")
    assert response.status_code == 503
    assert response.json()["error"] == "display_busy"
    assert response.headers["Retry-After"] == str(ledger_cache.DisplayBusy.retry_after)


def test_learning_gates_are_read_for_every_request(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The kept research record never carries the paid switches: they are read again for each request."""
    kept = {"agents": {"roles": ["x"], "gates": {"panel_switch": "KEPT"}}}
    monkeypatch.setattr(rl.LEARNING_VIEW, "get", lambda *_a, **_k: (dict(kept), "hit"))
    response = client.get("/api/v1/research/learning")
    assert response.status_code == 200
    assert response.headers["X-Display-Cache"] == "hit"
    gates = response.json()["agents"]["gates"]
    assert gates["panel_switch"] in (True, False) and gates["released"] is False


# --------------------------------------------------------------------------------------- on PostgreSQL
@on_postgres
def test_hit_until_a_table_it_read_changes(pg: TestClient) -> None:
    database, view, build = _db(pg), ledger_cache.View("t-insert"), Counted(_jobs)
    ledger_cache.clear(force=True)
    with database.session() as s:
        _job(s, 1)
    with database.session() as s:
        assert view.get(s, build) == ({"states": ["queued"]}, "miss")
        assert view.get(s, build) == ({"states": ["queued"]}, "hit")
        assert view._entries[()].tables == frozenset({"research_jobs"})
    with database.session() as s:
        _job(s, 2)
    with database.session() as s:  # no refresh source: the changed input is computed for this request
        assert view.get(s, build) == ({"states": ["queued", "queued"]}, "miss")
    assert build.runs == 2


@on_postgres
def test_an_update_and_a_delete_change_the_marks(pg: TestClient) -> None:
    """Status changes keep the row count: the xmin sum still moves (and a delete moves the count)."""
    database, view, build = _db(pg), ledger_cache.View("t-update"), Counted(_jobs)
    ledger_cache.clear(force=True)
    with database.session() as s:
        _job(s, 1)
    with database.session() as s:
        assert view.get(s, build)[1] == "miss"
    with database.session() as s:
        s.execute(update(ResearchJob).values(state="leased"))
    with database.session() as s:
        assert view.get(s, build) == ({"states": ["leased"]}, "miss")
        assert view.get(s, build)[1] == "hit"
    keys, settings = ledger_cache.View("t-delete"), Counted(lambda s: {"keys": sorted(s.scalars(select(DashboardSetting.key)))})
    with database.session() as s:
        s.add(DashboardSetting(key="t-display", value={}))
    with database.session() as s:
        assert keys.get(s, settings)[1] == "miss"
        s.execute(delete(DashboardSetting).where(DashboardSetting.key == "t-display"))
    with database.session() as s:
        assert keys.get(s, settings) == ({"keys": []}, "miss")


@on_postgres
def test_stale_is_served_while_one_refresh_runs(pg: TestClient) -> None:
    database, view = _db(pg), ledger_cache.View("t-stale")
    release, started = threading.Event(), threading.Event()

    def build(session: Any) -> dict[str, Any]:
        found = _jobs(session)
        if len(found["states"]) == 2:  # the refresh: hold it until the test looked
            started.set()
            release.wait(10)
        return found

    ledger_cache.clear(force=True)
    with database.session() as s:
        _job(s, 1)
    with database.session() as s:
        assert view.get(s, build, sessions=database.session)[1] == "miss"
    with database.session() as s:
        _job(s, 2)
    with database.session() as s:
        assert view.get(s, build, sessions=database.session) == ({"states": ["queued"]}, "stale")
        assert started.wait(10)
        assert view.get(s, build, sessions=database.session)[1] == "stale"  # one refresh, not two
        release.set()
    for _ in range(100):
        if not view._refreshing:
            break
        time.sleep(0.05)
    with database.session() as s:
        assert view.get(s, build, sessions=database.session) == ({"states": ["queued", "queued"]}, "hit")


@on_postgres
def test_the_value_and_its_marks_are_one_snapshot(pg: TestClient) -> None:
    """A row committed while the build runs is neither in the value nor in its marks: the next request sees it."""
    database, view = _db(pg), ledger_cache.View("t-snapshot")

    def build(session: Any) -> dict[str, Any]:
        first = _jobs(session)
        with database.session() as other:  # another writer commits in the middle of the computation
            _job(other, 9)
        second = _jobs(session)
        assert first == second  # REPEATABLE READ: the same snapshot
        return second

    ledger_cache.clear(force=True)
    with database.session() as s:
        assert view.get(s, build) == ({"states": []}, "miss")
    with database.session() as s:
        assert view.get(s, Counted(_jobs)) == ({"states": ["queued"]}, "miss")


@on_postgres
def test_a_waiting_request_holds_no_pooled_connection(pg: TestClient) -> None:
    database, view = _db(pg), ledger_cache.View("t-wait")
    inside, release = threading.Event(), threading.Event()

    def slow(session: Any) -> dict[str, Any]:
        inside.set()
        release.wait(10)
        return _jobs(session)

    ledger_cache.clear(force=True)
    results: list[str] = []

    def first() -> None:
        with database.session() as s:
            results.append(view.get(s, slow)[1])

    def second() -> None:
        with database.session() as s:
            results.append(view.get(s, slow)[1])

    one = threading.Thread(target=first)
    one.start()
    assert inside.wait(10)
    two = threading.Thread(target=second)
    two.start()
    time.sleep(0.3)  # the second request now waits for the running computation
    assert database.engine.pool.checkedout() == 1  # type: ignore[attr-defined]
    release.set()
    one.join(10)
    two.join(10)
    assert sorted(results) == ["hit", "miss"]


@on_postgres
def test_the_routes_answer_the_same_body_kept_or_not(pg: TestClient) -> None:
    """The Strategy Manager list and the research record: computed, kept and served again are byte for byte equal."""
    database = _db(pg)
    with database.session() as s:
        _factory(s, 3)
    with database.session() as s:
        for k in range(2):
            _evidence(s, f"ev-{k}", f"{k:064x}")

    def bodies() -> list[Any]:
        out = []
        for path in ("/api/v1/factory/manager?view=all", "/api/v1/research/learning"):
            response = pg.get(path)
            assert response.status_code == 200, response.text
            body = response.json()
            body.pop("reauth_expires_at", None)
            out.append((body, response.headers.get("X-Display-Cache")))
        return out

    computed = bodies()
    ledger_cache.clear(force=True)
    first, again = bodies(), bodies()
    assert [h for _, h in computed] == ["off", "off"]
    assert [h for _, h in first] == ["miss", "miss"] and [h for _, h in again] == ["hit", "hit"]
    assert [b for b, _ in computed] == [b for b, _ in first] == [b for b, _ in again]
    with database.session() as s:  # a new registered version: the list shows it at once
        s.add(FactoryStrategyVersion(id="f" * 64, strategy_id="SF-T-NEW", version_label="0.1", status="RESEARCH",
                                     engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M5", spec={},
                                     source_file="x.yaml"))  # fmt: skip
    seen = []
    for _ in range(100):  # served once more as it was (marked stale) while one refresh runs, then the new list
        response = pg.get("/api/v1/factory/manager?view=all")
        seen.append(response.headers["X-Display-Cache"])
        if "SF-T-NEW" in {v["strategy_id"] for v in response.json()["versions"]}:
            break
        time.sleep(0.05)
    assert seen[0] == "stale" and seen[-1] == "hit", seen


@on_postgres
def test_checks_within_a_second_share_one_reading(pg: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A burst of page opens reads the marks once; a change is seen as soon as the shared reading is older."""
    monkeypatch.setattr(ledger_cache, "MARKS_SHARED_S", 0.5)
    database, view, build = _db(pg), ledger_cache.View("t-shared"), Counted(_jobs)
    ledger_cache.clear(force=True)
    calls: list[int] = []
    real = ledger_cache.marks
    monkeypatch.setattr(ledger_cache, "marks", lambda s, t: calls.append(1) or real(s, t))
    with database.session() as s:
        assert view.get(s, build)[1] == "miss"
        reads = len(calls)
        assert [view.get(s, build)[1] for _ in range(5)] == ["hit"] * 5
        assert len(calls) == reads + 1  # five checks, one reading
    with database.session() as s:
        _job(s, 1)
    time.sleep(0.6)
    with database.session() as s:
        assert view.get(s, build) == ({"states": ["queued"]}, "miss")


# --------------------------------------------------------------------------------------- review fixes (2026-12-21)
def test_a_successful_write_is_noted_and_a_refusal_is_not(client: TestClient) -> None:
    before = ledger_cache._writes[0]
    assert client.put("/api/v1/settings/preferences", json={"refresh_seconds": 1}).status_code == 422
    assert ledger_cache._writes[0] == before
    assert client.put("/api/v1/settings/preferences", json={"refresh_seconds": 30}).status_code == 200
    assert ledger_cache._writes[0] == before + 1
    assert client.get("/api/v1/health").status_code == 200
    assert ledger_cache._writes[0] == before + 1


@on_postgres
def test_after_the_operators_write_a_changed_view_is_computed_not_served_stale(pg: TestClient) -> None:
    database = _db(pg)
    fresh, slow = ledger_cache.View("t-fresh"), ledger_cache.View("t-long-fresh", fresh_after_write=False)
    ledger_cache.clear(force=True)
    with database.session() as s:
        assert fresh.get(s, _jobs, sessions=database.session)[1] == "miss"
        assert slow.get(s, _jobs, sessions=database.session)[1] == "miss"
    with database.session() as s:
        _job(s, 1)
    ledger_cache.note_write()
    with database.session() as s:
        assert fresh.get(s, _jobs, sessions=database.session) == ({"states": ["queued"]}, "miss")
        assert slow.get(s, _jobs, sessions=database.session) == ({"states": []}, "stale")


@on_postgres
def test_one_setting_is_tracked_by_its_row(pg: TestClient) -> None:
    """The activation tick rewrites another setting every minute: a view that read one setting stays a hit."""
    database, view = _db(pg), ledger_cache.View("t-setting")

    def build(session: Any) -> dict[str, Any]:
        row = session.get(DashboardSetting, "t-mine")
        return {"value": None if row is None else row.value}

    ledger_cache.clear(force=True)
    with database.session() as s:
        s.add_all([DashboardSetting(key="t-mine", value={"n": 1}), DashboardSetting(key="t-other", value={"n": 1})])
    with database.session() as s:
        assert view.get(s, build)[1] == "miss"
        assert view._entries[()].tables == frozenset({"dashboard_settings#t-mine"})
    with database.session() as s:
        s.execute(update(DashboardSetting).where(DashboardSetting.key == "t-other").values(value={"n": 2}))
    with database.session() as s:
        assert view.get(s, build) == ({"value": {"n": 1}}, "hit")
        s.execute(update(DashboardSetting).where(DashboardSetting.key == "t-mine").values(value={"n": 3}))
    with database.session() as s:
        assert view.get(s, build) == ({"value": {"n": 3}}, "miss")


@on_postgres
def test_a_value_that_no_longer_belongs_to_its_key_is_answered_not_kept(pg: TestClient) -> None:
    """The router: the gateway or a lock moved while the request waited for its turn."""
    database, view = _db(pg), ledger_cache.View("t-accept")
    ledger_cache.clear(force=True)
    with database.session() as s:
        assert view.get(s, _jobs, "k", accept=lambda _v: False) == ({"states": []}, "miss")
        assert not view._entries
        assert view.get(s, _jobs, "k", accept=lambda _v: True)[1] == "miss"
        assert view.get(s, _jobs, "k")[1] == "hit"


@on_postgres
def test_a_guarded_computation_waits_without_a_connection(pg: TestClient) -> None:
    """The research record waits for the strategy dossier's turn (one lock) holding no pooled connection."""
    database, guard = _db(pg), threading.Lock()
    view = ledger_cache.View("t-guard", guard=guard)
    ledger_cache.clear(force=True)
    found: list[str] = []

    def request() -> None:
        with database.session() as s:
            found.append(view.get(s, _jobs)[1])

    with guard:
        waiting = threading.Thread(target=request)
        waiting.start()
        time.sleep(0.3)
        assert database.engine.pool.checkedout() == 0  # type: ignore[attr-defined]
    waiting.join(10)
    assert found == ["miss"]


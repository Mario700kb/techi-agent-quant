"""Multi-instrument bar datasets (techi-multiseries-dataset/1) and cross-asset features (techi-features-crossasset/1).

Synthetic fixtures only: no broker data, no network.
"""

from __future__ import annotations

import json
import math
import random
import statistics
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest

from maq_api.features import crossasset as ca
from maq_api.features import multiseries as ms

H1 = timedelta(hours=1)
SRC = {"server": "Synthetic-Demo", "gateway_format": "techi-test/1", "acquired_at": datetime(2026, 1, 1, tzinfo=UTC)}


def _bar(t: datetime, c: float) -> ms.Row:
    return (t, c, c + 0.5, c - 0.5, c + 0.1)


def _series(symbol: str, opens: list[datetime], *, tf: int = 60, base: float = 100.0,
            source: dict[str, object] | None = None) -> ms.Series:  # fmt: skip
    rows = tuple(_bar(t, base + i) for i, t in enumerate(opens))
    return ms.Series(symbol, tf, rows, SRC if source is None else source)


def _hourly(start: datetime, n: int, step: timedelta = H1) -> list[datetime]:
    return [start + k * step for k in range(n)]


def _reference(decisions: list[datetime], s: ms.Series, staleness: timedelta) -> list[float | None]:
    """Brute force as-of join: the latest bar CLOSED at or before t, within the staleness limit."""
    out: list[float | None] = []
    for t in decisions:
        closed = [r for r in s.rows if r[0] + s.timeframe <= t]
        if not closed:
            out.append(None)
            continue
        last = max(closed, key=lambda r: r[0])
        out.append(last[4] if t - (last[0] + s.timeframe) <= staleness else None)
    return out


# --------------------------------------------------------------------------- alignment
class TestAlign:
    start = datetime(2026, 3, 2, 0, 0, tzinfo=UTC)  # Monday

    def test_offset_bars_never_used_before_their_close(self) -> None:
        primary = _series("XAUUSD", _hourly(self.start, 24))
        sec = _series("EURUSD", _hourly(self.start + timedelta(minutes=30), 24))  # opens at :30
        decisions = ms.decision_times(primary)
        got = ms.align(decisions, sec, max_staleness=2 * H1)
        assert got == _reference(decisions, sec, 2 * H1)
        # decision 10:00: the 09:30 bar closes 10:30 (future); the 08:30 bar (closed 09:30) is the latest known
        t = self.start + timedelta(hours=10)
        i = decisions.index(t)
        bar_0830 = next(r for r in sec.rows if r[0] == self.start + timedelta(hours=8, minutes=30))
        assert got[i] == bar_0830[4]
        assert got[0] is None  # 01:00: the first bar (00:30) closes 01:30

    @pytest.mark.parametrize("tf", [15, 240])
    def test_other_timeframes_never_look_ahead(self, tf: int) -> None:
        primary = _series("XAUUSD", _hourly(self.start, 48))
        sec = _series("XAGUSD", _hourly(self.start, 48 * 60 // tf), tf=tf)
        decisions = ms.decision_times(primary)
        got = ms.align(decisions, sec, max_staleness=timedelta(hours=8))
        assert got == _reference(decisions, sec, timedelta(hours=8))
        closes = {r[4]: r[0] + sec.timeframe for r in sec.rows}
        for t, v in zip(decisions, got, strict=True):
            if v is not None:
                assert closes[v] <= t

    def test_bar_closing_exactly_at_the_decision_is_used(self) -> None:
        sec = _series("EURUSD", _hourly(self.start, 3))
        assert ms.align([self.start + H1], sec, max_staleness=timedelta(0)) == [sec.rows[0][4]]

    def test_future_bar_changes_do_not_change_the_past(self) -> None:
        sec = _series("EURUSD", _hourly(self.start, 30))
        decisions = _hourly(self.start + H1, 30)
        cut = self.start + timedelta(hours=12)
        later = ms.Series("EURUSD", 60, tuple((r[0], r[1] * 2, r[2] * 2, r[3] * 2, r[4] * 2) if r[0] + H1 > cut
                                              else r for r in sec.rows), SRC)  # fmt: skip
        a = ms.align(decisions, sec, max_staleness=H1)
        b = ms.align(decisions, later, max_staleness=H1)
        for t, x, y in zip(decisions, a, b, strict=True):
            if t <= cut:
                assert x == y

    def test_staleness_gives_none(self) -> None:
        sec = _series("EURUSD", _hourly(self.start, 3))  # last bar closes 03:00
        decisions = [self.start + timedelta(hours=h) for h in (3, 4, 5, 6)]
        assert ms.align(decisions, sec, max_staleness=2 * H1) == [sec.rows[2][4]] * 3 + [None]

    def test_missing_bars_stay_none_without_fill(self) -> None:
        opens = [t for k, t in enumerate(_hourly(self.start, 12)) if k not in (4, 5, 6)]
        sec = _series("EURUSD", opens)
        decisions = _hourly(self.start + H1, 12)
        got = ms.align(decisions, sec, max_staleness=timedelta(0))
        assert got[4:7] == [None, None, None]
        assert all(v is not None for k, v in enumerate(got) if k not in (4, 5, 6))
        assert len(sec.rows) == 9  # never filled

    def test_align_field_and_refusals(self) -> None:
        sec = _series("EURUSD", _hourly(self.start, 2))
        assert ms.align_field([self.start + H1], sec, "high", max_staleness=H1) == [sec.rows[0][2]]
        with pytest.raises(ValueError):
            ms.align_field([self.start + H1], sec, "volume", max_staleness=H1)
        with pytest.raises(ValueError, match="naive"):
            ms.align([datetime(2026, 3, 2, 1)], sec, max_staleness=H1)
        unordered = ms.Series("EURUSD", 60, (sec.rows[1], sec.rows[0]), SRC)
        with pytest.raises(ValueError, match="increasing"):
            ms.align([self.start + H1], unordered, max_staleness=H1)


# --------------------------------------------------------------------------- quality
def _gaps(opens: list[datetime]) -> dict[str, object]:
    q = ms.quality(_series("XAUUSD", opens))
    assert q["filled"] == 0 and q["rows"] == len(opens)
    gaps = q["gaps"]
    assert isinstance(gaps, dict)
    return gaps


def _without(start: datetime, end: datetime, holes: set[datetime]) -> list[datetime]:
    n = int((end - start) / H1)
    return [t for t in _hourly(start, n) if t not in holes]


class TestQuality:
    def test_daily_break_winter_and_summer(self) -> None:
        winter = datetime(2026, 1, 13, 22, tzinfo=UTC)  # Tue 17:00 EST
        summer = datetime(2026, 7, 14, 21, tzinfo=UTC)  # Tue 17:00 EDT
        for hole in (winter, summer):
            g = _gaps(_without(hole - 5 * H1, hole + 5 * H1, {hole}))
            assert (g["daily_break"], g["other"], g["weekend"]) == (1, 0, 0)
        # the same UTC hour in the other season is not the break
        for hole in (winter.replace(month=7, day=14), summer.replace(month=1, day=13)):
            g = _gaps(_without(hole - 5 * H1, hole + 5 * H1, {hole}))
            assert (g["daily_break"], g["other"]) == (0, 1)

    def test_two_missing_bars_at_the_break_are_other(self) -> None:
        hole = datetime(2026, 1, 13, 22, tzinfo=UTC)
        g = _gaps(_without(hole - 5 * H1, hole + 5 * H1, {hole, hole + H1}))
        assert (g["daily_break"], g["other"]) == (0, 1)
        assert g["other_examples"] == [{"after": (hole - H1).isoformat(), "next": (hole + 2 * H1).isoformat(),
                                        "missing_bars": 2}]  # fmt: skip

    def test_us_dst_change_week(self) -> None:
        # US DST starts Sunday 2026-03-08: break 22:00 UTC before, 21:00 UTC after; weekend 2026-03-06..08
        start = datetime(2026, 3, 2, 0, tzinfo=UTC)
        end = datetime(2026, 3, 13, 0, tzinfo=UTC)
        weekend = set(_hourly(datetime(2026, 3, 6, 22, tzinfo=UTC), 48))  # Fri 22:00 UTC .. Sun 21:00 UTC
        breaks = {datetime(2026, 3, d, 22, tzinfo=UTC) for d in (2, 3, 4, 5)}
        breaks |= {datetime(2026, 3, d, 21, tzinfo=UTC) for d in (9, 10, 11, 12)}
        g = _gaps(_without(start, end, weekend | breaks))
        assert (g["weekend"], g["daily_break"], g["other"]) == (1, 8, 0)
        # a winter-time hole after the change is unexplained
        g = _gaps(_without(start, end, weekend | {datetime(2026, 3, 10, 22, tzinfo=UTC)}))
        assert (g["weekend"], g["daily_break"], g["other"]) == (1, 0, 1)

    def test_summer_weekend_and_unexplained_gap(self) -> None:
        start = datetime(2026, 7, 13, 0, tzinfo=UTC)
        weekend = set(_hourly(datetime(2026, 7, 17, 21, tzinfo=UTC), 49))  # Fri 21:00 .. Sun 21:00 UTC
        g = _gaps(_without(start, datetime(2026, 7, 21, 0, tzinfo=UTC), weekend))
        assert (g["weekend"], g["other"]) == (1, 0)
        g = _gaps(_without(start, datetime(2026, 7, 16, 0, tzinfo=UTC), {datetime(2026, 7, 14, 9, tzinfo=UTC)}))
        assert (g["weekend"], g["daily_break"], g["other"]) == (0, 0, 1)

    def test_other_examples_are_bounded(self) -> None:
        start = datetime(2026, 1, 5, 1, tzinfo=UTC)  # no hole at 22:00 UTC (the winter break)
        holes = {start + timedelta(hours=3 * k + 1) for k in range(15)}
        g = _gaps(_without(start, start + timedelta(hours=46), holes))
        assert g["other"] == 15 and len(g["other_examples"]) == ms.GAP_EXAMPLES  # type: ignore[arg-type]

    def test_duplicates_non_increasing_bad_ohlc(self) -> None:
        t0 = datetime(2026, 1, 5, 0, tzinfo=UTC)
        rows = (_bar(t0, 10), _bar(t0, 10), _bar(t0 + 2 * H1, 10), _bar(t0 + H1, 10),
                (t0 + 3 * H1, 10.0, 9.0, 8.0, 9.5),     # high < open
                (t0 + 4 * H1, 10.0, 11.0, 10.5, 10.2),  # low > open
                (t0 + 5 * H1, 10.0, 11.0, 9.0, math.nan),
                (t0 + 6 * H1, 10.0, 11.0, 9.0, 10.5))  # fmt: skip
        q = ms.quality(ms.Series("XAUUSD", 60, rows, SRC))
        assert (q["duplicates"], q["non_increasing"], q["bad_ohlc"]) == (1, 1, 3)
        assert q["first_open"] == t0.isoformat() and q["last_open"] == (t0 + 6 * H1).isoformat()

    def test_naive_refused(self) -> None:
        with pytest.raises(ValueError, match="naive"):
            ms.quality(ms.Series("XAUUSD", 60, (_bar(datetime(2026, 1, 5), 1.0),), SRC))


# --------------------------------------------------------------------------- manifest
class TestManifest:
    t0 = datetime(2026, 6, 1, 0, tzinfo=UTC)
    window: ClassVar[dict[str, datetime]] = {"window_start": t0, "window_end": datetime(2026, 7, 1, tzinfo=UTC),
              "protected_from": datetime(2026, 8, 10, tzinfo=UTC)}  # fmt: skip

    def _set(self) -> tuple[ms.Series, list[ms.Series]]:
        opens = _hourly(self.t0, 50)
        return (_series("XAUUSD", opens, base=2300.0),
                [_series("EURUSD", opens, base=1.08), _series("XAGUSD", opens, base=29.0)])

    def test_deterministic_and_order_independent(self) -> None:
        p, secs = self._set()
        a = ms.manifest(p, secs, **self.window)
        b = ms.manifest(p, list(reversed(secs)), **self.window)
        assert a == b and json.loads(json.dumps(a)) == a
        assert a["format"] == ms.FORMAT and len(a["sha256"]) == 64
        assert [i["symbol"] for i in a["instruments"]] == ["XAUUSD", "EURUSD", "XAGUSD"]
        assert a["instruments"][0]["source"]["acquired_at"] == "2026-01-01T00:00:00+00:00"
        assert ms.sha256(p) == ms.sha256(_series("XAUUSD", _hourly(self.t0, 50), base=2300.0))

    def test_sensitive_to_a_tiny_price_change(self) -> None:
        p, secs = self._set()
        r = secs[0].rows
        bumped = ms.Series("EURUSD", 60, (*r[:10], (r[10][0], r[10][1], r[10][2], r[10][3], r[10][4] + 1e-6),
                                          *r[11:]), SRC)  # fmt: skip
        assert ms.sha256(bumped) != ms.sha256(secs[0])
        a = ms.manifest(p, secs, **self.window)
        b = ms.manifest(p, [bumped, secs[1]], **self.window)
        assert a["sha256"] != b["sha256"]

    def test_protected_window_refused(self) -> None:
        prot = datetime(2026, 8, 10, tzinfo=UTC)
        w = {**self.window, "window_end": prot}
        ok = _series("XAUUSD", _hourly(prot - 3 * H1, 3))  # the last bar closes exactly at protected_from
        ms.manifest(ok, [], **w)
        for opens in (_hourly(prot - 2 * H1, 3), _hourly(prot - 2 * H1 + timedelta(minutes=30), 2)):
            with pytest.raises(ValueError, match="protected"):
                ms.manifest(ok, [_series("EURUSD", opens)], **w)
        with pytest.raises(ValueError, match="protected"):
            ms.manifest(ok, [], **{**w, "window_end": prot + H1})

    def test_naive_mismatch_and_server_refused(self) -> None:
        p, secs = self._set()
        naive = ms.Series("EURUSD", 60, (_bar(datetime(2026, 6, 1), 1.0),), SRC)
        with pytest.raises(ValueError, match="naive"):
            ms.manifest(p, [naive], **self.window)
        with pytest.raises(ValueError, match="naive"):
            ms.manifest(p, secs, **{**self.window, "window_start": datetime(2026, 6, 1)})
        with pytest.raises(ValueError, match="timeframe"):
            ms.manifest(p, [_series("EURUSD", _hourly(self.t0, 5, timedelta(minutes=15)), tf=15)], **self.window)
        with pytest.raises(ValueError, match="server"):
            ms.manifest(p, [_series("EURUSD", _hourly(self.t0, 5), source={**SRC, "server": "Other"})],
                        **self.window)  # fmt: skip
        with pytest.raises(ValueError, match="duplicate"):
            ms.manifest(p, [secs[0], secs[0]], **self.window)
        dup = ms.Series("EURUSD", 60, (secs[0].rows[0], secs[0].rows[0]), SRC)
        with pytest.raises(ValueError, match="increasing"):
            ms.manifest(p, [dup], **self.window)


# --------------------------------------------------------------------------- cross-asset
PROXY = ca.PROXY_SYMBOLS


def _world(n: int, seed: int = 7) -> tuple[list[datetime], list[float | None], dict[str, list[float | None]]]:
    rng = random.Random(seed)
    base = {"XAUUSD": 2000.0, "XAGUSD": 25.0, "EURUSD": 1.1, "GBPUSD": 1.27, "USDJPY": 150.0, "USDCAD": 1.35,
            "USDSEK": 10.5, "USDCHF": 0.9, "AUDUSD": 0.66}  # fmt: skip
    paths: dict[str, list[float | None]] = {}
    common = [rng.gauss(0, 0.004) for _ in range(n)]
    for s, p0 in base.items():
        p = p0
        out: list[float | None] = []
        for k in range(n):
            shock = rng.gauss(0, 0.003) + (0.7 * common[k] if s in ("XAUUSD", "XAGUSD") else 0.0)
            p *= math.exp(shock)
            out.append(p)
        paths[s] = out
    times = [datetime(2025, 1, 6, 1, tzinfo=UTC) + k * H1 for k in range(n)]
    xau = paths.pop("XAUUSD")
    return times, xau, paths


class TestProxy:
    def test_weights_sum_to_one_and_not_dxy(self) -> None:
        assert math.isclose(math.fsum(ca.WEIGHTS.values()), 1.0, abs_tol=1e-12)
        # techi-usd-proxy/2: the four legs with full broker history (USDCAD / USDSEK start 2025: /1 is reference only)
        assert set(ca.WEIGHTS) == {"EURUSD", "USDJPY", "GBPUSD", "USDCHF"} <= set(ca.ORIENTATION)
        assert "AUDUSD" not in ca.WEIGHTS and ca.PROXY_FORMAT == "techi-usd-proxy/2"
        assert math.isclose(math.fsum(ca.WEIGHTS_V1.values()), 1.0, abs_tol=1e-12)
        assert ca.ORIENTATION["EURUSD"] == ca.ORIENTATION["GBPUSD"] == -1
        assert all(ca.ORIENTATION[s] == 1 for s in ("USDJPY", "USDCAD", "USDSEK", "USDCHF"))
        d = ca.describe()
        assert "NOT the ICE" in d["usd_proxy"]["not"] and "NOT the ICE" in (ca.__doc__ or "")
        assert json.loads(json.dumps(d)) == d and d["warmup_decisions"] == ca.WARMUP_DECISIONS == 524

    @pytest.mark.parametrize(("symbol", "direction"), [("EURUSD", -1), ("GBPUSD", -1), ("USDJPY", 1),
                                                       ("USDCHF", 1)])  # fmt: skip
    def test_orientation(self, symbol: str, direction: int) -> None:
        flat: dict[str, list[float | None]] = {s: [1.2, 1.2] for s in PROXY}
        flat[symbol] = [1.2, 1.3]
        p = ca.usd_proxy(flat, 2)
        assert p[0] is not None and p[1] is not None
        assert (p[1] - p[0]) * direction > 0
        assert math.isclose(p[1] - p[0], direction * ca.WEIGHTS[symbol] * math.log(1.3 / 1.2))

    def test_any_missing_component_gives_none(self) -> None:
        _, _, aligned = _world(5)
        for s in PROXY:
            a = {k: list(v) for k, v in aligned.items()}
            a[s][2] = None
            p = ca.usd_proxy(a, 5)
            assert p[2] is None and all(p[k] is not None for k in (0, 1, 3, 4))
        a = {k: list(v) for k, v in aligned.items()}
        a["AUDUSD"] = [None] * 5  # not a component
        assert all(v is not None for v in ca.usd_proxy(a, 5))
        a["USDSEK"] = [None] * 5  # not a /2 component: never read
        assert all(v is not None for v in ca.usd_proxy(a, 5))
        del a["USDCHF"]
        with pytest.raises(ValueError, match="USDCHF"):
            ca.usd_proxy(a, 5)


class TestFeatures:
    n = 700

    def test_warmup_and_shape(self) -> None:
        times, xau, aligned = _world(self.n)
        f = ca.compute(times, xau, aligned)
        assert tuple(f) == ca.FEATURES
        for name, values in f.items():
            w = ca.WARMUP[name]
            assert len(values) == self.n
            assert all(v is None for v in values[:w]), name
            assert all(v is not None for v in values[w:]), name

    def test_future_perturbation_and_prefix(self) -> None:
        times, xau, aligned = _world(self.n)
        full = ca.compute(times, xau, aligned)
        for cut in (30, 150, 560, 650):
            rng = random.Random(cut)
            xau2 = [v if k <= cut else (None if rng.random() < 0.2 else v * 1.3)  # type: ignore[operator]
                    for k, v in enumerate(xau)]  # fmt: skip
            al2 = {s: [v if k <= cut else (None if rng.random() < 0.2 else v * rng.uniform(0.5, 2))  # type: ignore[operator]
                       for k, v in enumerate(vals)] for s, vals in aligned.items()}  # fmt: skip
            pert = ca.compute(times, xau2, al2)
            pre = ca.compute(times[:cut + 1], xau[:cut + 1], {s: v[:cut + 1] for s, v in aligned.items()})
            for name in ca.FEATURES:
                assert pert[name][:cut + 1] == full[name][:cut + 1], (name, cut)
                assert pre[name] == full[name][:cut + 1], (name, cut)

    def test_definitions_against_statistics(self) -> None:
        times, xau, aligned = _world(self.n)
        f = ca.compute(times, xau, aligned)
        proxy = ca.usd_proxy(aligned, self.n)
        ret = [None if k < 24 else proxy[k] - proxy[k - 24] for k in range(self.n)]  # type: ignore[operator]
        i = 650
        assert f["usd_ret_24"][i] == ret[i]
        sd = statistics.stdev(ret[i - 500:i])  # type: ignore[type-var]
        assert math.isclose(f["usd_ret_z"][i], ret[i] / sd, rel_tol=1e-12)  # type: ignore[arg-type,operator]
        xag = aligned["XAGUSD"]
        assert math.isclose(f["xag_ret_24"][i], math.log(xag[i] / xag[i - 24]), rel_tol=1e-12)  # type: ignore[arg-type,operator]
        rel = math.log(xau[i] / xau[i - 24]) - math.log(xag[i] / xag[i - 24])  # type: ignore[operator]
        assert math.isclose(f["xau_xag_rel_24"][i], rel, rel_tol=1e-12, abs_tol=1e-15)  # type: ignore[arg-type]

    def test_correlation_matches_statistics(self) -> None:
        times, xau, aligned = _world(130)
        f = ca.compute(times, xau, aligned)
        xag = aligned["XAGUSD"]
        for i in (120, 129):
            a = [math.log(xau[k] / xau[k - 1]) for k in range(i - 119, i + 1)]  # type: ignore[operator]
            b = [math.log(xag[k] / xag[k - 1]) for k in range(i - 119, i + 1)]  # type: ignore[operator]
            assert math.isclose(f["xau_xag_corr_120"][i], statistics.correlation(a, b), rel_tol=1e-12)  # type: ignore[arg-type]
        assert f["xau_xag_corr_120"][120] > 0.3  # type: ignore[operator]  # the shared shock

    def test_correlation_hand_computed(self) -> None:
        # log returns x = (ln2, ln2, -ln2 ...) patterns: perfectly anti-correlated silver
        n = 121
        xau: list[float | None] = [2.0 ** (k % 2) for k in range(n)]
        aligned: dict[str, list[float | None]] = {s: [1.0] * n for s in PROXY}
        aligned["XAGUSD"] = [2.0 ** ((k + 1) % 2) for k in range(n)]
        times = [datetime(2025, 1, 6, tzinfo=UTC) + k * H1 for k in range(n)]
        f = ca.compute(times, xau, aligned)
        assert math.isclose(f["xau_xag_corr_120"][120], -1.0)  # type: ignore[arg-type]
        aligned["XAGUSD"] = [3.0] * n  # constant: no correlation defined
        assert ca.compute(times, xau, aligned)["xau_xag_corr_120"][120] is None

    def test_missing_inputs_give_none(self) -> None:
        times, xau, aligned = _world(self.n)
        aligned["USDJPY"][600] = None
        aligned["XAGUSD"][610] = None
        f = ca.compute(times, xau, aligned)
        assert f["usd_ret_24"][600] is None and f["usd_ret_24"][624] is None and f["usd_ret_24"][625] is not None
        assert f["usd_ret_z"][600] is None and f["usd_ret_z"][601] is not None  # one gap in the window is fine
        assert f["xag_ret_24"][610] is None and f["xau_xag_rel_24"][634] is None
        assert all(f["xau_xag_corr_120"][k] is None for k in range(610, 731) if k < self.n)
        # fewer than 100 defined values in the z window
        times, xau, aligned = _world(self.n)
        for k in range(150, 560):
            aligned["EURUSD"][k] = None
        z = ca.compute(times, xau, aligned)["usd_ret_z"]
        assert z[620] is None and z[690] is not None

    def test_deterministic_and_refusals(self) -> None:
        times, xau, aligned = _world(self.n)
        assert ca.compute(times, xau, aligned) == ca.compute(list(times), list(xau), dict(aligned))
        with pytest.raises(ValueError, match="aware"):
            ca.compute([t.replace(tzinfo=None) for t in times], xau, aligned)
        with pytest.raises(ValueError, match="increasing"):
            ca.compute(list(reversed(times)), xau, aligned)
        with pytest.raises(ValueError, match="XAGUSD"):
            ca.compute(times, xau, {s: v for s, v in aligned.items() if s != "XAGUSD"})
        with pytest.raises(ValueError, match="xau_closes"):
            ca.compute(times, xau[:-1], aligned)


# --------------------------------------------------------------------------- H1 dollar / silver data under gold decisions
def _walk(symbol: str, start: datetime, n: int, seed: int, base: float) -> ms.Series:
    rng, p, rows = random.Random(seed), base, []
    for k in range(n):
        o, p = p, p * math.exp(rng.gauss(0, 0.002))
        rows.append((start + k * H1, o, max(o, p) * 1.0001, min(o, p) * 0.9999, p))
    return ms.Series(symbol, 60, tuple(rows), SRC)


class TestHourlySecondariesUnderFasterDecisions:
    """What a cross-market hypothesis relies on: gold decides on M15 or H1, the dollar and silver bars are H1."""

    #: a week across the US clock change of 2026-03-08 (the bars are UTC: no hour repeats or disappears)
    start = datetime(2026, 3, 5, 0, 0, tzinfo=UTC)
    hours = 24 * 40

    def _columns(self, step: timedelta, legs: dict[str, ms.Series], gold: list[float]) -> dict[str, list[float | None]]:
        from maq_api.features import featurefile

        times = [self.start + (k + 1) * step for k in range(len(gold))]
        return featurefile.external_columns(times, gold, legs, max_staleness=3 * step)

    def _legs(self) -> dict[str, ms.Series]:
        base = {"EURUSD": 1.1, "USDJPY": 150.0, "GBPUSD": 1.27, "USDCHF": 0.9, "XAGUSD": 23.0}
        return {s: _walk(s, self.start, self.hours, i, b) for i, (s, b) in enumerate(base.items())}

    def test_an_m15_decision_reads_only_the_last_closed_hour(self) -> None:
        sec = self._legs()["EURUSD"]
        decisions = [self.start + (k + 1) * timedelta(minutes=15) for k in range(self.hours * 4)]
        got = ms.align(decisions, sec, max_staleness=timedelta(minutes=45))
        by_open = {r[0]: r[4] for r in sec.rows}
        for t, v in zip(decisions, got, strict=True):
            hour = t.replace(minute=0)  # the bar that CLOSED at this full hour opened one hour earlier
            assert v == by_open.get(hour - H1)
        assert got[:3] == [None, None, None]  # nothing has closed yet: never the running bar

    @pytest.mark.parametrize("minutes", [15, 60])
    def test_changing_the_running_and_later_hours_never_changes_a_decision(self, minutes: int) -> None:
        step, legs = timedelta(minutes=minutes), self._legs()
        n = self.hours * 60 // minutes
        rng = random.Random(77)
        gold = [2000.0 * math.exp(rng.gauss(0, 0.001)) for _ in range(n)]
        cut = self.start + timedelta(hours=self.hours - 48)
        shocked = {s: ms.Series(s, 60, tuple(r if r[0] + H1 <= cut else (r[0], *(v * 1.3 for v in r[1:]))
                                             for r in x.rows), SRC) for s, x in legs.items()}  # fmt: skip
        before, after = self._columns(step, legs, gold), self._columns(step, shocked, gold)
        known = int((cut - self.start) / step)  # decisions up to and including the cut
        for name in ca.FEATURES:
            assert before[name][:known] == after[name][:known]
        assert before["usd_ret_z"][known - 1] is not None  # the comparison is not about empty values
        assert before["usd_ret_24"][known + 4 :] != after["usd_ret_24"][known + 4 :]

    def test_a_missing_hour_of_one_leg_gives_no_value_and_never_an_old_one(self) -> None:
        legs = self._legs()
        hole = self.start + timedelta(hours=700)
        legs["USDCHF"] = ms.Series("USDCHF", 60, tuple(
            r for r in legs["USDCHF"].rows if not hole <= r[0] < hole + 6 * H1), SRC)  # fmt: skip
        got = self._columns(H1, legs, [2000.0 + k % 7 for k in range(self.hours)])["usd_ret_24"]
        # decision index i closes at start + (i + 1) h; bars 700..705 are missing, three hours are bridged
        assert [got[i] is None for i in range(699, 707)] == [False] * 4 + [True] * 3 + [False]

    def test_lags_are_bars_not_hours_and_the_silver_correlation_needs_hourly_decisions(self) -> None:
        """Pinned limits for whoever writes a hypothesis: 24 bars are 24 h on H1 and 6 h on M15; and on M15 the H1
        silver price moves once in four decisions, so ``xau_xag_corr_120`` is far too low there even for two markets
        that move together exactly."""
        rng, quarter = random.Random(5), [2000.0]
        for _ in range(self.hours * 4 - 1):
            quarter.append(quarter[-1] * math.exp(rng.gauss(0, 0.001)))
        hourly = quarter[3::4]
        legs = self._legs()
        legs["XAGUSD"] = ms.Series("XAGUSD", 60, tuple((self.start + k * H1, *([p / 80] * 4))
                                                       for k, p in enumerate(hourly)), SRC)  # fmt: skip
        h1 = self._columns(H1, legs, hourly)
        m15 = self._columns(timedelta(minutes=15), legs, quarter)
        assert min(v for v in h1["xau_xag_corr_120"] if v is not None) > 0.999
        defined = [v for v in m15["xau_xag_corr_120"] if v is not None]
        assert statistics.mean(defined) < 0.5
        i = self.hours - 1  # the same instant: the last hour's close
        assert m15["xag_ret_24"][4 * i + 3] == pytest.approx(math.log(hourly[i] / hourly[i - 6]))
        assert h1["xag_ret_24"][i] == pytest.approx(math.log(hourly[i] / hourly[i - 24]))

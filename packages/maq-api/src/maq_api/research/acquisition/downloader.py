"""A6 acquisition: plan, store, resumable run, status and the storage estimate.

Store layout (outside Git; ``MAQ_RESEARCH_ACQUISITION_DIR``)::

    <root>/<source>/<SYMBOL>/<YYYY-MM>/original/<server file name>   the ORIGINAL file, written once (0440)
    <root>/<source>/<SYMBOL>/<YYYY-MM>/partition.json                 current state (atomic replace)
    <root>/<source>/<SYMBOL>/<YYYY-MM>/events.jsonl                   append-only attempt log
    <root>/<source>/<SYMBOL>/<YYYY-MM>/derived/<SYMBOL>_M1_<YYYY-MM>_<source>.csv   techi-thirdparty-bars/1

Rules: the hold-out is refused in the PLAN, before any request (a month ending within a day of 2026-08-10); a
blocked source is refused; one run downloads at most ``limit`` partitions; HTTP 429 stops the whole run (no hammering);
network errors and 5xx retry with backoff (3 attempts); an original is never overwritten (a different file for the
same partition is a conflict); the same bytes for two partitions are a duplicate; a download is refused when the
store would pass ``max_store_bytes`` or leave less than ``min_free_bytes`` on the disk. Nothing is registered,
classified or validated here: the derived file goes through ``maq-api research-data inspect|register``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.research.jobs import PROTECTED_FROM

from . import clock
from . import parquet_store as pqs
from . import sources as src
from . import ticks as tk

STATE: Final = "techi-acquisition-partition/1"
MAX_ATTEMPTS: Final = 3
DEFAULT_MAX_STORE_BYTES: Final = 5 * 1024**3
DEFAULT_MIN_FREE_BYTES: Final = 15 * 1024**3
#: measured on the verified 2018-01 HistData XAUUSD partition (the only measurement so far)
MEASURED_2018_01: Final = {"zip_bytes": 14_315_562, "csv_bytes": 149_695_605, "ticks": 3_326_569}
SYMBOL_SPEC: Final[dict[str, dict[str, Any]]] = {"XAUUSD": {"point": 0.01, "digits": 2}}


class AcquisitionRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def _month(text: str) -> tuple[int, int]:
    try:
        when = datetime.strptime(text, "%Y-%m")
    except ValueError:
        raise AcquisitionRefused("bad_month", f"{text!r} is not YYYY-MM") from None
    return when.year, when.month


def month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    start = datetime(year, month, 1, tzinfo=UTC)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=UTC)
    return start, end


@dataclass(frozen=True)
class Plan:
    source: str
    symbol: str
    partitions: list[str] = field(default_factory=list)


def plan(source: str, symbol: str, first: str, last: str) -> Plan:
    """The partitions to fetch; refused BEFORE any request when a month reaches the protected window."""
    if source not in src.SOURCES:
        raise AcquisitionRefused("unknown_source", source)
    if src.SOURCES[source]["status"] != "available":
        raise AcquisitionRefused("source_blocked", str(src.SOURCES[source]["blocked_reason"]))
    if symbol not in SYMBOL_SPEC:
        raise AcquisitionRefused("unknown_symbol", f"{symbol}: no reviewed symbol specification")
    (y, m), (ly, lm) = _month(first), _month(last)
    if (y, m) > (ly, lm):
        raise AcquisitionRefused("bad_range", "from after to")
    out: list[str] = []
    while (y, m) <= (ly, lm):
        _, end = month_bounds(y, m)
        if end + timedelta(hours=12) >= PROTECTED_FROM - timedelta(
            days=1
        ):  # source clocks lag UTC by < 12 h
            raise AcquisitionRefused(
                "holdout_refused", f"{y}-{m:02d} reaches the protected window: nothing fetched"
            )
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return Plan(source, symbol, out)


class Store:
    def __init__(self, root: Path) -> None:
        if not root.is_absolute():
            raise AcquisitionRefused(
                "invalid_store", "the acquisition store must be an absolute path"
            )
        self.root = root

    def dir(self, source: str, symbol: str, partition: str) -> Path:
        return self.root / source / symbol / partition

    def state(self, source: str, symbol: str, partition: str) -> dict[str, Any]:
        path = self.dir(source, symbol, partition) / "partition.json"
        if path.is_file():
            return dict(json.loads(path.read_text()))
        return {"format": STATE, "source": source, "symbol": symbol, "partition": partition, "state": "planned",
                "attempts": 0}  # fmt: skip

    def save(self, st: dict[str, Any]) -> None:
        folder = self.dir(st["source"], st["symbol"], st["partition"])
        folder.mkdir(parents=True, exist_ok=True, mode=0o750)
        tmp = folder / "partition.json.tmp"
        tmp.write_text(json.dumps(st, indent=2, sort_keys=True, default=str))
        os.replace(tmp, folder / "partition.json")

    def event(self, st: dict[str, Any], **entry: Any) -> None:
        folder = self.dir(st["source"], st["symbol"], st["partition"])
        folder.mkdir(parents=True, exist_ok=True, mode=0o750)
        with (folder / "events.jsonl").open("a") as log:
            log.write(
                json.dumps({"at": datetime.now(UTC).isoformat(), **entry}, default=str) + "\n"
            )

    def write_once(self, path: Path, body: bytes) -> str:
        """Write a file once: an identical existing file is kept, a different one is a conflict."""
        digest = hashlib.sha256(body).hexdigest()
        if path.exists():
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise AcquisitionRefused(
                    "original_conflict", f"{path.name} exists with other bytes: never replaced"
                )
            return digest
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
        tmp = path.with_name(path.name + ".part")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(body)
        os.chmod(tmp, 0o440)
        os.link(tmp, path)  # refuses to replace
        tmp.unlink()
        return digest

    def used_bytes(self) -> int:
        if not self.root.exists():
            return 0
        return sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())

    def partitions(self) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        return [json.loads(p.read_text()) for p in sorted(self.root.glob("*/*/*/partition.json"))]


@dataclass
class Limits:
    limit: int = 1
    max_store_bytes: int = DEFAULT_MAX_STORE_BYTES
    min_free_bytes: int = DEFAULT_MIN_FREE_BYTES
    pause_seconds: float = 5.0


def _expected_bytes(store: Store) -> int:
    sizes = [int(p["original"]["bytes"]) for p in store.partitions() if p.get("original")]
    return max(sizes) if sizes else MEASURED_2018_01["zip_bytes"]


def verify(store: Store, st: dict[str, Any], reader: Any) -> dict[str, Any]:
    """Quality + derived bars from the stored ORIGINAL (re-run safe)."""
    folder = store.dir(st["source"], st["symbol"], st["partition"])
    original = (folder / "original" / st["original"]["filename"]).read_bytes()
    if hashlib.sha256(original).hexdigest() != st["original"]["sha256"]:
        raise AcquisitionRefused(
            "original_changed", "the stored original no longer matches its sha256"
        )
    start, end = reader.window(*_month(st["partition"]))  # the source file's own month, in UTC
    spec = SYMBOL_SPEC[st["symbol"]]
    quality, bars = tk.assess(reader.ticks(original), start=start, end=end, point=spec["point"])
    st["quality"] = quality
    st["archive"] = {
        **reader.csv_info(original),
        "status_report": (reader.status_report(original) or "")[:4000],
    }
    name = f"{st['symbol']}_M1_{st['partition']}_{st['source']}.csv"
    path = folder / "derived" / name
    if path.exists():  # a superseded derived file is archived, never silently replaced
        old = hashlib.sha256(path.read_bytes()).hexdigest()
        keep = folder / "history" / f"{old[:16]}_{name}"
        keep.parent.mkdir(parents=True, exist_ok=True)
        if not keep.exists():
            os.replace(path, keep)
        else:
            path.chmod(0o640)
            path.unlink()
    st["derived"] = None
    if bars:
        segs = quality["timestamps"]["segments"]
        derivation = "; ".join(d for _, key, d in clock.SEGMENTS if key in segs) or "none"
        data = tk.bar_file(bars, source=st["source"], source_sha256=st["original"]["sha256"],
                           partition=st["partition"], symbol=st["symbol"], clock_rule=reader.clock,
                           derivation=derivation, excluded=quality["timestamps"]["duplicate_block_rows"],
                           point=float(spec["point"]), digits=int(spec["digits"]),
                           spread_varies=bool(quality["spread_points"]["varies"]), start=start, end=end)  # fmt: skip
        digest = store.write_once(path, data)
        st["derived"] = {"filename": name, "sha256": digest, "bytes": len(data), "rows": len(bars),
                         "format": "techi-thirdparty-bars/1", "clock_rule": reader.clock}  # fmt: skip
    # MCI: span tag (provider-independent), compressed Parquet ticks + timing-only clock audit, immutable manifest
    st["span"] = span_tag(start, end)
    pq_name = f"{st['symbol']}_ticks_{st['partition']}_{st['source']}.parquet"
    pq_meta = {"source": st["source"], "symbol": st["symbol"], "partition": st["partition"],
               "original_sha256": st["original"]["sha256"], "clock_rule": reader.clock,
               "span_class": st["span"]["class"]}  # fmt: skip
    st["parquet"] = pqs.write_ticks(folder / "parquet" / pq_name, reader.ticks(original), metadata=pq_meta)
    check = pqs.verify_file(folder / "parquet" / pq_name, st["parquet"])
    clock_verdict = st["parquet"]["clock_audit"]["verdict"]
    st["state"] = ("quarantined" if quality["timestamps"]["quarantined"]
                   else "parquet_failed" if not check["ok"]
                   else "clock_unverified" if clock_verdict == "inconsistent"
                   else "verified" if quality["derivable"] else "quality_failed")  # fmt: skip
    st["verified_at"] = datetime.now(UTC).isoformat()
    st["manifest"] = pqs.write_manifest(folder, {
        "source": st["source"], "symbol": st["symbol"], "partition": st["partition"], "state": st["state"],
        "span": st["span"], "licence": src.LICENCES.get(st["source"]), "provenance": st.get("provenance"),
        "original": st["original"], "parquet": {k: v for k, v in st["parquet"].items() if k != "clock_audit"},
        "parquet_check": check, "derived": st.get("derived"), "clock_rule": reader.clock,
        "clock_verdict": clock_verdict,
        "integrity": {k: quality.get(k) for k in ("ticks", "ticks_in_partition", "outside_partition", "exact_duplicates",
                                                  "same_timestamp", "non_increasing", "ask_below_bid",
                                                  "weekday_gaps_over_5min", "coverage", "spread_points", "issues")},
    })  # fmt: skip
    return st


def span_tag(start: datetime, end: datetime) -> dict[str, Any]:
    """The partition's span classes (provider-independent): ``techi-span/1`` and the confirmatory register."""
    from maq_api.research import confirmatory_spans, spans

    confirm = confirmatory_spans.classify(start, end)
    if confirm["class"] != "NOT_E" and not confirmatory_spans.released_window(start, end):
        return {"class": confirm["class"], "access": "integrity_only_until_g4c_claim",
                "confirm_register_sha256": confirm["register_sha256"]}  # fmt: skip
    found = spans.classify(start, end)
    return {"class": found["span_class"], "spans": found["spans"], "unclassified_part": found["unclassified_part"],
            "register_sha256": found["register_sha256"]}  # fmt: skip


def reverify(p: Plan, store: Store) -> dict[str, Any]:
    """Re-run quality, timestamp normalization and bars for every stored original of the plan: NO network, no
    download. The previous manifest and derived file are archived under ``history/`` (never silently replaced)."""
    reader = src.reader(p.source)
    results: list[dict[str, Any]] = []
    for partition in p.partitions:
        st = store.state(p.source, p.symbol, partition)
        folder = store.dir(p.source, p.symbol, partition)
        if (
            not st.get("original")
            or not (folder / "original" / st["original"]["filename"]).is_file()
        ):
            results.append(
                {"partition": partition, "state": st["state"], "skipped": "no stored original"}
            )
            continue
        manifest = folder / "partition.json"
        if manifest.is_file():
            raw = manifest.read_bytes()
            keep = folder / "history" / f"partition-{hashlib.sha256(raw).hexdigest()[:16]}.json"
            keep.parent.mkdir(parents=True, exist_ok=True)
            if not keep.exists():
                keep.write_bytes(raw)
        before = st["state"]
        try:
            verify(store, st, reader)
            st.pop("error", None)
        except src.SourceError as error:
            st["state"], st["error"] = (
                "quality_failed",
                {"code": error.code, "detail": str(error)[:300]},
            )
        store.save(st)
        store.event(st, action="reverify", clock_rule=reader.clock, before=before, result=st["state"],
                    derived=(st.get("derived") or {}).get("sha256"))  # fmt: skip
        q = st.get("quality") or {}
        results.append({"partition": partition, "before": before, "state": st["state"], "issues": q.get("issues"),
                        "duplicate_block_rows": (q.get("timestamps") or {}).get("duplicate_block_rows"),
                        "outage_hours": (q.get("coverage") or {}).get("outage_hours"),
                        "derived_sha256": (st.get("derived") or {}).get("sha256")})  # fmt: skip
    return {
        "source": p.source,
        "symbol": p.symbol,
        "clock_rule": reader.clock,
        "results": results,
        "states": {
            k: sum(1 for r in results if r["state"] == k) for k in {r["state"] for r in results}
        },
    }


def run(
    p: Plan, store: Store, transport: src.Transport, limits: Limits, *,
    sleep: Callable[[float], None] = time.sleep, free_bytes: Callable[[Path], int] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Fetch and verify up to ``limits.limit`` partitions of the plan (verified ones are skipped)."""
    reader = src.reader(p.source)
    check = preflight(p, store, limits, free_bytes=free_bytes)
    no_room = check["partitions_that_fit"] == 0
    if 0 < check["recommended_limit"] < limits.limit:  # AD-04: a smaller batch, never a deletion
        limits = Limits(limit=max(0, check["recommended_limit"]), max_store_bytes=limits.max_store_bytes,
                        min_free_bytes=limits.min_free_bytes, pause_seconds=limits.pause_seconds)  # fmt: skip
    free = free_bytes or (
        lambda root: shutil.disk_usage(root if root.exists() else root.parent).free
    )
    done: list[dict[str, Any]] = []
    fetched = 0
    stopped: str | None = None
    for partition in p.partitions:
        st = store.state(p.source, p.symbol, partition)
        folder = store.dir(p.source, p.symbol, partition)
        if (
            st["state"] == "verified"
            and (folder / "original" / st["original"]["filename"]).is_file()
            and (st.get("derived") or {}).get("clock_rule")
            == reader.clock  # else: re-derived below
            and st.get("parquet") and st.get("manifest")  # MCI: earlier partitions get Parquet + manifest
        ):
            done.append({"partition": partition, "state": "verified", "skipped": True})
            continue
        if st.get("original") and (folder / "original" / st["original"]["filename"]).is_file():
            done.append(
                {
                    "partition": partition,
                    "state": verify(store, st, reader)["state"],
                    "resumed": True,
                }
            )
            store.save(st)
            continue
        if no_room:
            stopped = "storage_limit: preflight: no partition fits under max_store_bytes and min_free_bytes"
            break
        if fetched >= limits.limit:
            done.append({"partition": partition, "state": st["state"], "deferred": "limit"})
            continue
        expected = _expected_bytes(store)
        if store.used_bytes() + expected > limits.max_store_bytes:
            stopped = "storage_limit: the store would pass max_store_bytes"
            break
        if free(store.root) - expected < limits.min_free_bytes:
            stopped = "storage_limit: the disk would keep less than min_free_bytes"
            break
        if fetched:
            sleep(limits.pause_seconds)
        got: src.Downloaded | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            st["attempts"] = int(st.get("attempts", 0)) + 1
            st["state"] = "downloading"
            store.save(st)
            try:
                year, month = _month(partition)
                got = reader.fetch(transport, p.symbol, year, month)
                store.event(st, attempt=attempt, result="downloaded", bytes=len(got.body))
                break
            except src.SourceError as error:
                store.event(st, attempt=attempt, result=error.code, detail=str(error)[:300])
                st["last_error"] = error.code
                if error.code == "http_429":
                    st["state"] = "rate_limited"
                    store.save(st)
                    stopped = "rate_limited: the source answered 429; the run stops (resume later)"
                    break
                if not (error.code.startswith("http_5") or error.code == "network"):
                    st["state"] = "failed"
                    break
                if attempt < MAX_ATTEMPTS:
                    sleep(10.0 * 3 ** (attempt - 1))
            except OSError as error:  # network
                store.event(st, attempt=attempt, result="network", detail=type(error).__name__)
                st["last_error"] = "network"
                if attempt < MAX_ATTEMPTS:
                    sleep(10.0 * 3 ** (attempt - 1))
        if stopped:
            break
        if got is None:
            st["state"] = "failed" if st["state"] != "rate_limited" else st["state"]
            store.save(st)
            fetched += 1  # a failed partition uses the run's limit too
            done.append(
                {"partition": partition, "state": st["state"], "error": st.get("last_error")}
            )
            continue
        digest = hashlib.sha256(got.body).hexdigest()
        twin = next((o["partition"] for o in store.partitions()
                     if o.get("original", {}).get("sha256") == digest and o["partition"] != partition), None)  # fmt: skip
        if twin:
            st.update(state="duplicate", duplicate_of=twin, last_error="duplicate_original")
            store.event(st, result="duplicate", of=twin, sha256=digest)
            store.save(st)
            done.append({"partition": partition, "state": "duplicate", "of": twin})
            fetched += 1
            continue
        store.write_once(folder / "original" / got.filename, got.body)
        st["original"] = {"filename": got.filename, "sha256": digest, "bytes": len(got.body), "url": got.url,
                          "http": got.http, "fetched_at": datetime.now(UTC).isoformat()}  # fmt: skip
        st["provenance"] = {"source": p.source, "evaluation": src.SOURCES[p.source], "clock": reader.clock,
                            "client": src.USER_AGENT}  # fmt: skip
        st["state"] = "downloaded"
        store.save(st)
        fetched += 1
        verify(store, st, reader)
        store.event(st, result=st["state"], derived=(st.get("derived") or {}).get("sha256"))
        store.save(st)
        done.append({"partition": partition, "state": st["state"], "sha256": digest})
    return {"source": p.source, "symbol": p.symbol, "planned": len(p.partitions), "fetched": fetched,
            "results": done, "stopped": stopped}  # fmt: skip


def preflight(p: Plan, store: Store, limits: Limits, *, free_bytes: Callable[[Path], int] | None = None,
              tick_factor: float = 3.0) -> dict[str, Any]:  # fmt: skip
    """AD-04 capacity check BEFORE any request: the projected bytes of the partitions still to fetch (the largest
    measured original x ``tick_factor`` as the conservative high bound, plus the derived files) against the room left
    under ``max_store_bytes`` and above ``min_free_bytes``. Never deletes anything: when the plan does not fit, the
    batch is REDUCED (``recommended_limit``); zero means nothing may be fetched."""
    free = free_bytes or (lambda root: shutil.disk_usage(root if root.exists() else root.parent).free)
    todo = [x for x in p.partitions
            if store.state(p.source, p.symbol, x).get("state") not in ("verified", "duplicate")]  # fmt: skip
    per = int(_expected_bytes(store) * tick_factor * 2) + 3 * 1024**2  # original + Parquet (0.63x measured; 1x bound) + M1
    room = min(limits.max_store_bytes - store.used_bytes(), free(store.root) - limits.min_free_bytes)
    fit = max(0, room // per) if per > 0 else 0
    return {"partitions_to_fetch": len(todo), "projected_bytes_per_partition": per,
            "projected_bytes": per * len(todo), "room_bytes": max(0, room), "fits": per * len(todo) <= room,
            "partitions_that_fit": int(fit), "recommended_limit": int(min(limits.limit, fit, len(todo))),
            "rule": "reduce the batch; never delete unrelated files"}  # fmt: skip


def estimate(partitions: list[dict[str, Any]], months: int) -> dict[str, Any]:
    """MODELED storage for ``months`` partitions from the measured ones (tick density may grow in later years: the
    high bound assumes 3x the measured month, an assumption, not a measurement)."""
    measured = [p for p in partitions if p.get("original") and p.get("archive")]
    if measured:
        zip_b = max(int(p["original"]["bytes"]) for p in measured)
        csv_b = max(int(p["archive"]["uncompressed_bytes"]) for p in measured)
        der_b = max(int((p.get("derived") or {}).get("bytes", 0)) for p in measured)
        basis = f"measured on {len(measured)} partition(s): {', '.join(p['partition'] for p in measured)}"
    else:
        zip_b, csv_b, der_b = (
            MEASURED_2018_01["zip_bytes"],
            MEASURED_2018_01["csv_bytes"],
            2_200_000,
        )
        basis = "measured on the 2018-01 HistData XAUUSD sample"
    gib = 1024**3
    return {
        "months": months, "basis": basis, "basis_kind": "modeled",
        "assumption": "later years may hold up to 3x the measured tick density (high bound); not measured",
        "originals_gib": {"low": round(months * zip_b / gib, 2), "high": round(3 * months * zip_b / gib, 2)},
        "derived_m1_gib": {"low": round(months * der_b / gib, 2), "high": round(months * der_b * 1.05 / gib, 2)},
        "uncompressed_ticks_gib_never_stored": {"low": round(months * csv_b / gib, 1),
                                                "high": round(3 * months * csv_b / gib, 1)},
        "note": "originals stay zipped; ticks are streamed from the zip and never extracted to disk",
    }  # fmt: skip


def status(root: Path | None) -> dict[str, Any]:
    """What the API shows (reads the store only; no network)."""
    rows = Store(root).partitions() if root is not None and root.is_absolute() else []
    view = []
    for p in rows:
        q = p.get("quality") or {}
        view.append({"source": p["source"], "symbol": p["symbol"], "partition": p["partition"], "state": p["state"],
                     "attempts": p.get("attempts", 0), "last_error": p.get("last_error"),
                     "duplicate_of": p.get("duplicate_of"), "original": p.get("original"),
                     "derived": p.get("derived"), "span": p.get("span"),
                     "parquet": {k: v for k, v in (p.get("parquet") or {}).items() if k != "clock_audit"} or None,
                     "clock_verdict": ((p.get("parquet") or {}).get("clock_audit") or {}).get("verdict"),
                     "manifest": p.get("manifest"), "quality": {k: q.get(k) for k in (
                         "ticks", "ticks_in_partition", "first_utc", "last_utc", "exact_duplicates",
                         "same_timestamp", "non_increasing", "ask_below_bid", "outside_partition",
                         "weekday_gaps_over_5min", "m1_bars", "ok")} | {"spread": q.get("spread_points")}})  # fmt: skip
    return {"configured": root is not None, "partitions": view, "sources": src.SOURCES, "licences": src.LICENCES,
            "estimate_2018_2023": estimate(rows, 72),
            "used_bytes": sum(int((p.get("original") or {}).get("bytes", 0)) + int((p.get("derived") or {})
                              .get("bytes", 0)) + int((p.get("parquet") or {}).get("bytes", 0)) for p in rows),
            "datasets": {f"{s}/{y}": pqs.dataset_manifest([p for p in rows if (p["source"], p["symbol"]) == (s, y)
                                                           and p.get("original")], source=s, symbol=y)["dataset_id"]
                         for s, y in {(p["source"], p["symbol"]) for p in rows}}}  # fmt: skip

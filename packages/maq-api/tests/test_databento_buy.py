"""The command that buys the approved GC lists: never above the limit, never twice, never an unverified file. No network."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]


def tool() -> Any:
    spec = importlib.util.spec_from_file_location("databento_buy", ROOT / "tools/research/databento_buy.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["databento_buy"] = module
    spec.loader.exec_module(module)
    return module


class Vendor:
    """The account at the vendor: prices, jobs, files."""

    def __init__(self, price: float = 0.8, lose_answer: bool = False, body: bytes = b"data") -> None:
        self.price, self.lose, self.body, self.jobs, self.calls = price, lose_answer, body, [], []  # type: ignore[var-annotated]

    def __call__(self, call: str, fields: dict[str, str], key: str) -> Any:
        self.calls.append(call)
        if call == "metadata.get_cost":
            return self.price
        if call == "batch.submit_job":
            day = "T00:00:00.000000000Z"
            split = None if fields["split_duration"] == "none" else fields["split_duration"]  # as the vendor answers
            self.jobs.append({**fields, "split_duration": split, "id": f"J{len(self.jobs)}", "state": "done", "start": fields["start"] + day, "end": fields["end"] + day,
                              "cost_usd": self.price, "record_count": 7, "billed_size": 9})  # fmt: skip
            if self.lose:
                raise TimeoutError
            return self.jobs[-1]
        if call == "batch.list_jobs":
            return [{"id": j["id"], "state": j["state"]} for j in self.jobs]
        if call == "batch.get_job_details":
            return next(j for j in self.jobs if j["id"] == fields["job_id"])
        if call == "symbology.resolve":
            whole = {"d0": "2024-06-03", "d1": "2024-06-08"}
            return {"result": {"GC.v.0": [{**whole, "s": "42"}]} if fields["stype_in"] == "continuous" else {"42": [{**whole, "s": "GCQ4"}]}}
        return [{"filename": "a.csv.zst", "size": len(self.body), "hash": "sha256:" + hashlib.sha256(self.body).hexdigest(),
                 "urls": {"https": "https://api.databento.com/v0/batch/download/x/a.csv.zst"}}]  # fmt: skip

    def fetch(self, url: str, target: Path, key: str) -> None:
        self.calls.append("fetch")
        target.write_bytes(self.body)


def run(t: Any, vendor: Vendor, tmp_path: Path, *more: str) -> int:
    key = tmp_path / "key"
    key.write_text("db-secret")
    key.chmod(0o600)
    return int(t.main(["sample", "--key-file", str(key), "--out", str(tmp_path / "out"), *more], vendor, vendor.fetch))


def test_nothing_is_ordered_without_the_word(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t, vendor = tool(), Vendor()
    assert t.main(["sample"]) == 0 and run(t, vendor, tmp_path) == 0
    assert set(vendor.calls) == {"metadata.get_cost"} and "db-secret" not in capsys.readouterr().out


def test_the_sample_is_bought_once_and_verified(tmp_path: Path) -> None:
    t, vendor = tool(), Vendor()
    assert run(t, vendor, tmp_path, "--execute") == 0 and run(t, vendor, tmp_path, "--execute") == 0
    assert vendor.calls.count("batch.submit_job") == 3 and vendor.calls.count("fetch") == 3
    text = (tmp_path / "out/MANIFEST.json").read_text()
    assert [o["schema"] for o in json.loads(text)["orders"]] == ["tbbo", "mbp-1", "mbo"] and "db-secret" not in text
    assert json.loads((tmp_path / "out/CONTRACTS.json").read_text())[0]["contract"] == "GCQ4"


def test_above_the_limit_nothing_is_ordered(tmp_path: Path) -> None:
    t, vendor = tool(), Vendor(price=1.01)
    with pytest.raises(SystemExit, match="above the approved"):
        run(t, vendor, tmp_path, "--execute")
    assert not vendor.jobs


def test_a_lost_answer_is_looked_up_and_never_repeated(tmp_path: Path) -> None:
    t, vendor = tool(), Vendor(lose_answer=True)
    assert run(t, vendor, tmp_path, "--execute") == 0 and len(vendor.jobs) == 3

    def silent(call: str, fields: dict[str, str], key: str) -> Any:
        if call == "batch.submit_job":
            raise TimeoutError
        return [] if call == "batch.list_jobs" else 0.5

    with pytest.raises(SystemExit, match="Check the account"):
        t.order_all(t.PURCHASES["sample"], "db-x", silent)


def test_a_wrong_file_address_or_call_is_refused(tmp_path: Path) -> None:
    t, vendor = tool(), Vendor()
    vendor.fetch = lambda url, target, key: target.write_bytes(b"other")  # type: ignore[method-assign,assignment,return-value]
    with pytest.raises(SystemExit, match="not the one"):
        run(t, vendor, tmp_path, "--execute")
    with pytest.raises(SystemExit, match="refused"):
        t.fetch("https://elsewhere/a", tmp_path / "a", "db-x")
    with pytest.raises(ValueError):
        t.send("timeseries.get_range", {}, "db-x")


def test_every_order_is_inside_the_authorized_periods() -> None:
    from datetime import UTC, datetime

    from maq_api.research import comex

    t = tool()
    assert {k: (p.cap_usd, len(p.orders)) for k, p in t.PURCHASES.items()} == {"sample": (3.0, 3), "development": (72.0, 1)}
    for o in [o for p in t.PURCHASES.values() for o in p.orders]:
        comex.check_window(*(datetime.fromisoformat(o[k]).replace(tzinfo=UTC) for k in ("start", "end")), source="synthetic")

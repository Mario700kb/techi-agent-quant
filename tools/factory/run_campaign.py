"""Strategy Factory Phase D: the local campaign runner (Mac, engine branch; writes files only).

  uv run python tools/factory/run_campaign.py --snapshot snapshot.json --export export.csv \
    --out-dir campaign_rehearsal --operator-approval "<who, date, what>"

* **Authorization:** an operator approval text is required; the snapshot must hash to its recorded
  sha256; the engine commit must be this checkout's HEAD with a clean tree; the export must be the
  snapshot's dataset.
* **Evaluation:** one ``backtest.run_trial`` per frozen candidate (every planned configuration, the
  frozen gates, scenarios and seeds); no optimisation; the hold-out bars never reach the engine.
  A candidate that is not backtest-ready is REJECTED (not evaluated); an engine error ABANDONS it
  with its reason (never retried). Nothing is silently dropped: every candidate ends in the bundle.
* **Safety:** sequential (one candidate at a time, the bars loaded once); an exclusive lock file
  prevents two runners on one output directory; SIGINT/SIGTERM stop after writing nothing partial
  (the journal records ``interrupted``); every file is written atomically (temporary + rename).
* **Resume:** a re-run with the same inputs skips every candidate whose trial file is in the
  journal and still hashes to it (idempotent; nothing is evaluated twice); an interrupted candidate
  is evaluated again from scratch. The bundle is written only when every candidate is accounted for.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from maq_api.factory import backtest, mt5_export, protocol
from maq_api.factory.campaign import canonical_sha
from maq_api.factory.spec import load

NAMES = ("indicators", "bid_basis", "timezone", "costs", "spread_profile")


class RunnerError(RuntimeError):
    pass


def trial_bytes(trial: dict[str, Any]) -> bytes:
    return json.dumps(trial, indent=1, sort_keys=True, default=str).encode()


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def git_head(repo: Path) -> tuple[str, bool]:
    """This checkout's HEAD and whether packages/ and tools/ are clean (a fixed argv, no input)."""
    git = shutil.which("git")
    if git is None:
        raise RunnerError("git is not available: the engine commit cannot be verified")
    head = subprocess.run([git, "-C", str(repo), "rev-parse", "HEAD"],  # noqa: S603 - fixed argv
                          capture_output=True, text=True, check=True).stdout.strip()  # fmt: skip
    dirty = subprocess.run([git, "-C", str(repo), "status", "--porcelain", "--", "packages", "tools"],  # noqa: S603
                           capture_output=True, text=True, check=True).stdout.strip()  # fmt: skip
    return head, not dirty


class Interrupted(Exception):
    pass


def run(snapshot_file: Path, export_file: Path, out_dir: Path, approval: str, *,
        head: Callable[[], tuple[str, bool]] | None = None,
        on_candidate: Callable[[int], None] | None = None, seeds: int | None = None) -> dict[str, Any]:  # fmt: skip
    """Evaluate the campaign; return the bundle summary. ``on_candidate`` is a test hook called
    before each evaluation (it may raise ``Interrupted``)."""
    if len(approval.strip()) < 10:
        raise RunnerError("an explicit operator approval text is required")
    stored = json.loads(snapshot_file.read_text())
    snap, snap_sha = stored["snapshot"], stored["sha256"]
    if canonical_sha(snap) != snap_sha:
        raise RunnerError("the snapshot does not hash to its recorded sha256")
    commit, clean = (head or (lambda: git_head(Path(__file__).resolve().parents[2])))()
    if not commit.startswith(snap["engine_commit"]) or not clean:
        raise RunnerError(
            f"the engine must be commit {snap['engine_commit']} with a clean tree (here {commit[:12]}, clean={clean})"
        )
    export = mt5_export.parse(export_file.read_bytes())
    if export.sha256 != snap["dataset_sha256"]:
        raise RunnerError("the export is not the snapshot's dataset")
    bars = backtest.load_bars(export, snap["rule"])
    boundary = bars[protocol.split(len(bars)).oos_end].time
    if boundary != datetime.fromisoformat(snap["split"]["holdout_from_utc"]):
        raise RunnerError(
            f"the hold-out starts at {boundary.isoformat()} here, not at the snapshot's boundary"
        )
    del bars
    out_dir.mkdir(parents=True, exist_ok=True)
    lock = out_dir / ".lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise RunnerError(
            f"another runner holds {lock} (remove it only if no runner is active)"
        ) from None
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    journal_file = out_dir / "journal.json"
    journal = (
        json.loads(journal_file.read_text())
        if journal_file.exists()
        else {"snapshot_sha256": snap_sha, "entries": {}}
    )
    if journal["snapshot_sha256"] != snap_sha:
        lock.unlink()
        raise RunnerError("the output directory belongs to another snapshot")

    def stop(_signum: int, _frame: Any) -> None:
        raise Interrupted("stopped by a signal")

    previous = {s: signal.signal(s, stop) for s in (signal.SIGINT, signal.SIGTERM)}
    try:
        cost = snap["cost_profile"]
        profile_result = {"profile": cost["profile"], "profile_sha256": cost["profile_sha256"]}
        for cand in snap["candidates"]:
            key = str(cand["candidate_id"])
            done = journal["entries"].get(key)
            if done and done["status"] in ("evaluated", "abandoned", "rejected"):
                if done["status"] != "evaluated":
                    continue
                path = out_dir / done["file"]
                if (
                    path.exists()
                    and hashlib.sha256(path.read_bytes()).hexdigest() == done["trial_sha256"]
                ):
                    continue  # resume: already evaluated, file intact
            if on_candidate is not None:
                on_candidate(cand["candidate_id"])
            entry: dict[str, Any]
            if not cand["backtest_ready"]:
                entry = {
                    "status": "rejected",
                    "reason": "evidence not backtest-ready: "
                    + "; ".join(cand.get("open") or [])[:400],
                }
            else:
                try:
                    kwargs: dict[str, Any] = {"seeds": seeds} if seeds else {}
                    trial = backtest.run_trial(
                        load(cand["spec"]), cand["version_id"], export, server=snap["broker"]["server"],
                        status={"server": snap["broker"]["server"], "backtest_ready": True, "open": []}, rule=snap["rule"],
                        profile_result=profile_result, profile_server=snap["broker"]["server"],
                        commission_per_lot=snap["costs"]["commission_per_lot_round_trip"],
                        swap_long_points=snap["costs"]["swap_long"], swap_short_points=snap["costs"]["swap_short"],
                        code_commit=snap["engine_commit"], prior_trial_sharpes=snap["prior_sharpes"], **kwargs,
                    )  # fmt: skip
                    trial["inputs"] = {"snapshot_sha256": snap_sha, "operator_approval": approval,
                                       "evidence_trials": {n: cand["inherited_evidence"][n]["row"] for n in NAMES}}  # fmt: skip
                    trial["campaign"] = {
                        "name": snap["campaign"]["name"],
                        "candidate_id": cand["candidate_id"],
                    }
                    data = trial_bytes(trial)
                    name = f"candidate_{cand['candidate_id']}.json"
                    _atomic_write(out_dir / name, data)
                    entry = {"status": "evaluated", "file": name, "trial_sha256": hashlib.sha256(data).hexdigest(),
                             "verdict": trial["verdict"]}  # fmt: skip
                except (backtest.BacktestError, NotImplementedError, ValueError, KeyError) as error:
                    entry = {
                        "status": "abandoned",
                        "reason": f"{type(error).__name__}: {str(error)[:300]}",
                    }
            journal["entries"][key] = entry
            _atomic_write(journal_file, json.dumps(journal, indent=1, sort_keys=True).encode())
    except Interrupted as stopped:
        journal["interrupted"] = str(stopped)
        _atomic_write(journal_file, json.dumps(journal, indent=1, sort_keys=True).encode())
        raise
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)
        lock.unlink(missing_ok=True)
    journal.pop("interrupted", None)
    _atomic_write(journal_file, json.dumps(journal, indent=1, sort_keys=True).encode())
    entries = []
    for cand in snap["candidates"]:
        e = journal["entries"][str(cand["candidate_id"])]
        item: dict[str, Any] = {
            "candidate_id": cand["candidate_id"],
            "version_id": cand["version_id"],
            "status": e["status"],
        }
        if e["status"] == "evaluated":
            item["trial"] = json.loads((out_dir / e["file"]).read_text())
            item["trial_sha256"] = e["trial_sha256"]
        else:
            item["reason"] = e["reason"]
        entries.append(item)
    bundle = {"format": "techi-campaign-results/1", "campaign": snap["campaign"]["name"], "snapshot_sha256": snap_sha,
              "engine_commit": snap["engine_commit"], "operator_approval": approval, "entries": entries}  # fmt: skip
    data = json.dumps(bundle, sort_keys=True, default=str).encode()
    _atomic_write(out_dir / "campaign_results.json", data)
    return {"bundle": str(out_dir / "campaign_results.json"), "bundle_sha256": hashlib.sha256(data).hexdigest(),
            "statuses": {s: sum(1 for e in entries if e["status"] == s) for s in ("evaluated", "abandoned", "rejected")}}  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--export", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--operator-approval", required=True)
    a = parser.parse_args(argv)
    try:
        print(
            json.dumps(run(Path(a.snapshot), Path(a.export), Path(a.out_dir), a.operator_approval))
        )
    except Interrupted as stopped:
        print(f"INTERRUPTED: {stopped}; re-run the same command to resume", file=sys.stderr)
        return 130
    except (RunnerError, mt5_export.ExportError) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

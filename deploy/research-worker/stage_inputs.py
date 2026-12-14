"""OD-09: fill the research worker's read-only input store from REGISTERED records only (idempotent).

Runs once in the research-engine image, as 10001, with the store writable (``README.md`` in this folder):

* ``strategies/<version id>.json``: every registered strategy version (``factory_strategy_versions``), written only when
  the stored spec re-loads to the same version id;
* ``datasets/<sha256>``: every registered ``research_dataset`` wholly inside a registered D span, copied from the
  acquisition store (``derived/*.csv``) or ``--extra`` only when the file hashes to the registered sha256. Nothing else is ever copied: no V, U or H
  partition can enter the store (the job gate and the runner refuse such windows again);
* ``costs/<sha256>``: ``techi-research-costs/2`` for every published ``research_cost_profile``, scenario ``base`` and
  each stress scenario the profile declares; a profile the runner refuses is reported and skipped (never patched);
* ``features/<sha256>``: every registered ``research_feature_dataset`` (``techi-feature-file/1``, all spans class D),
  copied from ``--features-dir`` (``*.json``) only when the file hashes to the registered sha256 (Market Intelligence);
* ``index.json``: what each file is (for the operator; the dashboard lists the hashes).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from sqlalchemy import select

from maq_api.db.models import FactoryStrategyVersion
from maq_api.db.session import Database
from maq_api.factory.spec import load as load_strategy
from maq_api.services import config_versions as cv
from maq_api.services import research_costs, research_datasets, research_feature_datasets
from research_engine import runner

#: XAUUSD contract (IC Markets): 0.01 point and tick, 1 USD per tick per lot, 100 oz, 0.01 lot grid
CONTRACT = {"point": 0.01, "tick_size": 0.01, "tick_value": 1.0, "volume_min": 0.01, "volume_step": 0.01,
            "contract_size": 100.0}  # fmt: skip
#: the trade-server clock the session buckets refer to (D-SF-9, IC Markets)
TIMEZONE_RULE = "gmt2_gmt3_us_dst"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_once(path: Path, data: bytes) -> str:
    if path.exists():
        if path.read_bytes() != data:
            raise SystemExit(f"stage_inputs: {path} exists with other content (never overwritten)")
        return "kept"
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.chmod(0o440)
    os.replace(tmp, path)
    return "written"


def database_url() -> str:
    parts = urllib.parse.urlsplit(os.environ["TECHI_WORKER_DATABASE_URL"])
    password = Path(os.environ["TECHI_WORKER_DB_PASSWORD_FILE"]).read_text(encoding="utf-8").strip()
    netloc = f"{parts.username}:{urllib.parse.quote(password, safe='')}@{parts.hostname}:{parts.port or 5432}"
    return urllib.parse.urlunsplit(parts._replace(netloc=netloc))


def stage_features_only(args: argparse.Namespace) -> int:
    """Market Intelligence (v03.19.2): the additive feature staging. The existing index is kept byte-for-byte except
    its ``features`` key; costs, datasets and strategies are neither re-derived nor touched."""
    if args.features_dir is None:
        raise SystemExit("stage_inputs --features-only: --features-dir is required")
    (args.store / "features").mkdir(parents=True, exist_ok=True)
    index_path = args.store / "index.json"
    index: dict[str, Any] = json.loads(index_path.read_text(encoding="utf-8"))
    found: dict[str, Any] = dict(index.get("features") or {})
    database = Database(database_url())
    try:
        with database.session() as session:
            features = research_feature_datasets.registered(session)
    finally:
        database.dispose()
    for path in sorted(args.features_dir.glob("*.json")):
        data = path.read_bytes()
        digest = sha256(data)
        if digest in features:
            state = write_once(args.store / "features" / digest, data)
            found[digest] = {**features.pop(digest), "file": state}
    index["features"] = found
    tmp = index_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(index, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, index_path)
    print(json.dumps({"features": {k[:16]: v.get("file") for k, v in found.items()},
                      "registered_not_found": sorted(k[:16] for k in features)}, indent=1))  # fmt: skip
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument(
        "--acquisition", type=Path, required=True, help="the A6 acquisition store (read only)"
    )
    parser.add_argument(
        "--extra", type=Path, help="a folder of further registered dataset files (*.csv, read only)"
    )
    parser.add_argument("--features-dir", type=Path,
                        help="a folder of registered techi-feature-file/1 files (*.json, read only)")  # fmt: skip
    parser.add_argument("--features-only", action="store_true",
                        help="ADDITIVE: stage only the registered feature files and add them to the existing "
                             "index.json; every other index entry and store file stays exactly as it is")  # fmt: skip
    args = parser.parse_args(argv)
    if args.features_only:
        return stage_features_only(args)
    for folder in ("strategies", "datasets", "costs", "features"):
        (args.store / folder).mkdir(parents=True, exist_ok=True)
    index: dict[str, Any] = {"format": "techi-research-store-index/1", "strategies": {}, "datasets": {},
                             "costs": {}, "features": {}, "skipped": []}  # fmt: skip
    database = Database(database_url())
    try:
        with database.session() as session:
            for row in session.scalars(
                select(FactoryStrategyVersion).order_by(FactoryStrategyVersion.id)
            ):
                spec = load_strategy(row.spec)
                if spec.version_id() != row.id:
                    index["skipped"].append(
                        {"strategy": row.id, "why": "spec does not re-load to its id"}
                    )
                    continue
                state = write_once(args.store / "strategies" / f"{row.id}.json",
                                   json.dumps(row.spec, sort_keys=True).encode())  # fmt: skip
                index["strategies"][row.id] = {"strategy_id": row.strategy_id, "version": row.version_label,
                                               "timeframe": row.timeframe, "status": row.status, "file": state}  # fmt: skip
            registered: dict[str, dict[str, Any]] = {}
            for doc in cv.documents(session, research_datasets.KIND):
                content = cv.get_version(
                    session, research_datasets.KIND, doc["key"], doc["latest_version"]
                ).content
                # the span register decides (OD-18): a dataset wholly inside a registered D span is development
                # data; the proposal may say C (previously used: never validation), which development allows
                span = (content.get("classification") or {}).get("registered") or {}
                if span.get("span_class") == "D" and not span.get("unclassified_part"):
                    registered[str(content["sha256"])] = {
                        "key": doc["key"],
                        "years": content["coverage"]["years"],
                        "spans": span.get("spans"),
                        "proposed_class": (content.get("classification") or {}).get(
                            "proposed_class"
                        ),
                        # the registered UTC range (an MT5 export's header is broker-server time)
                        "first_utc": (content.get("time") or {}).get("first_utc"),
                        "last_utc": (content.get("time") or {}).get("last_utc"),
                    }
            sources = sorted(args.acquisition.glob("*/*/*/derived/*.csv"))
            if args.extra is not None:
                sources += sorted(args.extra.glob("*.csv"))
            for csv in sources:
                data = csv.read_bytes()
                digest = sha256(data)
                if digest in registered:
                    state = write_once(args.store / "datasets" / digest, data)
                    partition = csv.parent.parent.name if csv.parent.name == "derived" else csv.stem
                    index["datasets"][digest] = {**registered.pop(digest), "partition": partition,
                                                 "class": "D", "file": state}  # fmt: skip
            index["skipped"] += [
                {"dataset": k, "why": "registered file not found"} for k in registered
            ]
            features = research_feature_datasets.registered(session)
            for path in sorted(args.features_dir.glob("*.json")) if args.features_dir is not None else []:
                data = path.read_bytes()
                digest = sha256(data)
                if digest in features:
                    state = write_once(args.store / "features" / digest, data)
                    index["features"][digest] = {**features.pop(digest), "file": state}
            index["skipped"] += [{"feature_file": k, "why": "registered file not found"} for k in features]
            for doc in cv.documents(session, research_costs.KIND):
                view = cv.view(
                    cv.get_version(session, research_costs.KIND, doc["key"], doc["latest_version"])
                )
                content = cv.get_version(
                    session, research_costs.KIND, doc["key"], doc["latest_version"]
                ).content
                for scenario in ["base", *sorted(content.get("scenarios") or {})]:
                    try:
                        data = runner.build_costs_v2(content, key=doc["key"], version=int(doc["latest_version"]),
                                                     profile_sha256=view["sha256"], scenario=scenario,
                                                     timezone_rule=TIMEZONE_RULE, contract=CONTRACT)  # fmt: skip
                    except runner.RunError as error:
                        index["skipped"].append({"cost_profile": doc["key"], "scenario": scenario,
                                                 "why": f"{error.code}: {error}"[:200]})  # fmt: skip
                        continue
                    digest = sha256(data)
                    state = write_once(args.store / "costs" / digest, data)
                    index["costs"][digest] = {"profile": doc["key"], "name": content.get("name"),
                                              "scenario": scenario, "file": state}  # fmt: skip
    finally:
        database.dispose()
    (args.store / "index.json").write_text(
        json.dumps(index, indent=1, sort_keys=True), encoding="utf-8"
    )
    print(json.dumps({k: (len(v) if isinstance(v, dict) else v) for k, v in index.items() if k != "format"},
                     indent=1))  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())

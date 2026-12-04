"""Merge registered monthly HistData D partitions into ONE robustness dataset (techi-thirdparty-bars/1).

    python merge_histdata.py --index /store/index.json --datasets /store/datasets --out FILE \
        --first 2018-01 --last 2021-11

Only partitions the staging index lists as registered class D (``xauusd-histdata-d``) are read, in month order; each
file must hash to its registered sha256 and continue the previous one (strictly increasing bar times). The merged
header keeps the partitions' keys: ``partition`` = XAUUSD_M1_HISTDATA_D_<first>_<last>, the first/last bar and the row
count of the merged rows, ``source_sha256`` = sha256 of the ordered list of the partition sha256 values. The result is
registered like any dataset (``maq-api research-data register``); nothing else is derived or estimated.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

SPAN = "xauusd-histdata-d"


def split(data: bytes) -> tuple[list[str], str, list[str]]:
    lines = data.decode("ascii").splitlines()
    head = [x for x in lines if x.startswith("#")]
    body = [x for x in lines if not x.startswith("#")]
    return head, body[0], body[1:]


def merge(files: list[tuple[str, bytes]], first: str, last: str) -> bytes:
    heads, columns, rows, shas = [], None, [], []
    previous = ""
    for sha, data in files:
        if hashlib.sha256(data).hexdigest() != sha:
            raise SystemExit(
                f"merge: a partition does not hash to its registered sha256 ({sha[:12]})"
            )
        head, cols, body = split(data)
        if columns is not None and cols != columns:
            raise SystemExit("merge: the partitions have different columns")
        if body and previous and body[0][:19] <= previous:
            raise SystemExit("merge: bar times do not increase across partitions")
        columns = cols
        heads.append(dict(line[2:].split("=", 1) for line in head))
        rows += body
        previous = body[-1][:19] if body else previous
        shas.append(sha)
    if not rows or columns is None:
        raise SystemExit("merge: no rows")
    meta = dict(heads[0])
    meta.update(partition=f"XAUUSD_M1_HISTDATA_D_{first}_{last}",
                source_sha256=hashlib.sha256(json.dumps(shas).encode()).hexdigest(),
                timezone_derivation="source-local times converted by techi-histdata-clock/1 per partition "
                                    f"({len(shas)} registered partitions {first}..{last})",
                requested_from=heads[0]["requested_from"], requested_to=heads[-1]["requested_to"],
                first_bar=rows[0][:19], last_bar=rows[-1][:19], rows=str(len(rows)))  # fmt: skip
    return ("\n".join([*(f"# {k}={v}" for k, v in meta.items()), columns, *rows]) + "\n").encode(
        "ascii"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--datasets", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--first", required=True)
    parser.add_argument("--last", required=True)
    args = parser.parse_args(argv)
    index = json.loads(args.index.read_text())
    months = sorted((d["partition"], sha) for sha, d in (index.get("datasets") or {}).items()
                    if SPAN in (d.get("spans") or []) and args.first <= str(d.get("partition")) <= args.last)  # fmt: skip
    if not months:
        raise SystemExit("merge: no registered partition in range")
    data = merge(
        [(sha, (args.datasets / sha).read_bytes()) for _, sha in months], args.first, args.last
    )
    args.out.write_bytes(data)
    print(json.dumps({"partitions": len(months), "first": months[0][0], "last": months[-1][0],
                      "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}))  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())

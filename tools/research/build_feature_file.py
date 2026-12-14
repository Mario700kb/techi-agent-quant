"""Build the ``techi-feature-file/1`` of the cross-asset series from read-only gateway range exports (JSON lines of
``techi-gateway-rates-range/1`` pages, as recorded in the acquisition evidence). Rows are kept only inside the
declared class-D spans; nothing is filled. Usage:

    uv run python tools/research/build_feature_file.py --pages A.jsonl [B.jsonl] --out FILE
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from maq_api.features import crossasset, featurefile, multiseries
from maq_api.research import jobs

#: the class-D spans of the span register (xauusd-histdata-d, xauusd-factory-is)
SPANS = ((datetime(2018, 1, 1, tzinfo=UTC), datetime(2021, 12, 31, tzinfo=UTC)),
         (datetime(2024, 1, 1, tzinfo=UTC), datetime(2025, 9, 25, 9, 40, tzinfo=UTC)))  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows: dict[str, dict[str, list]] = {}
    servers = set()
    for path in args.pages:
        for line in path.read_text().splitlines():
            page = json.loads(line)
            if page.get("status") != 200:
                continue
            servers.add(page.get("server"))
            for b in page["bars"]:
                rows.setdefault(page["symbol"], {})[b[0]] = b
    if len(servers) != 1:
        raise SystemExit(f"expected one server, found {servers}")
    hour = timedelta(hours=1)
    series = []
    for sym in featurefile.REQUIRED:
        kept = []
        for b in sorted(rows.get(sym, {}).values(), key=lambda x: x[0]):
            t = datetime.fromisoformat(b[0]).astimezone(UTC)
            if any(a <= t and t + hour <= e for a, e in SPANS):
                kept.append((t, float(b[1]), float(b[2]), float(b[3]), float(b[4])))
        series.append(multiseries.Series(symbol=sym, timeframe_minutes=60, rows=tuple(kept),
                                         source={"server": next(iter(servers)),
                                                 "gateway": "techi-gateway-rates-range/1"}))  # fmt: skip
    raw = featurefile.build(series, spans=SPANS, protected_from=jobs.PROTECTED_FROM,
                            source={"server": next(iter(servers)), "gateway": "techi-gateway-rates-range/1",
                                    "terminal": "ea-scalping (read-only export)", "proxy": crossasset.PROXY_FORMAT})  # fmt: skip
    args.out.write_bytes(raw)
    print(json.dumps({"sha256": featurefile.sha256(raw), "bytes": len(raw),
                      "rows": {s.symbol: len(s.rows) for s in series}}))  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""T-SAFE-02: no Binance order, margin, futures or account-write path anywhere in the source.

Phase 3.4 (PHASE_3_4_BINANCE_PLAN) reads Binance public market data only. This test scans every
source file the system runs (packages, services, the top-level Python packages, scripts and the
dashboard) for the endpoints and WS-API methods that place, change or cancel orders, borrow,
trade futures, transfer or withdraw. Adding any of them needs a new ADR and the operator's
approval first; then this list changes with it, visibly.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ["packages", "services", "agents", "data", "deepseek", "execution", "fusion",
           "orchestrator", "plugins", "risk", "tools", "validation", "scripts", "dashboard/src"]  # fmt: skip
SUFFIXES = {".py", ".ts", ".tsx", ".js", ".mjs", ".yaml", ".yml", ".toml", ".json"}
SKIP_PARTS = {"node_modules", "__pycache__", ".venv", "dist", "build"}

FORBIDDEN = re.compile(
    r"/api/v3/order"  # order, order/test, order/cancelReplace, order/amend...
    r"|/api/v3/openOrders|/api/v3/allOrders|/api/v3/myTrades"
    r"|orderList|/api/v3/sor|/api/v3/userDataStream"
    r"|/sapi/v1/margin|/sapi/v1/capital/withdraw|/sapi/v1/asset/transfer|/sapi/v1/sub-account"
    r"|/fapi/|/dapi/|/papi/|/eapi/"
    r"|[\"']order\.(place|cancel|test|modify|amend|status)[\"']"  # WS-API methods
    r"|X-MBX-APIKEY",  # no signed or keyed Binance request in 3.4
    re.IGNORECASE,
)


def _sources() -> list[Path]:
    files: list[Path] = []
    for top in SCANNED:
        base = ROOT / top
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if (path.is_file() and path.suffix in SUFFIXES
                    and not SKIP_PARTS & set(path.parts)
                    and path.resolve() != Path(__file__).resolve()):  # fmt: skip
                files.append(path)
    return files


def test_the_scan_covers_the_binance_client() -> None:
    names = {p.relative_to(ROOT).as_posix() for p in _sources()}
    assert "packages/maq-markets/src/maq_markets/binance/client.py" in names
    assert len(names) > 200


@pytest.mark.parametrize(
    "sample",
    ['"/api/v3/order"', "'/api/v3/order/test'", '"/sapi/v1/margin/loan"', '"/fapi/v1/order"',
     '{"method": "order.place"}', '"X-MBX-APIKEY"', '"/api/v3/orderList/oco"'],
)  # fmt: skip
def test_the_patterns_catch_order_paths(sample: str) -> None:
    assert FORBIDDEN.search(sample)


def test_no_live_order_path_exists() -> None:
    hits = []
    for path in _sources():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if FORBIDDEN.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()[:120]}")
    assert hits == [], "order / account-write paths found:\n" + "\n".join(hits)

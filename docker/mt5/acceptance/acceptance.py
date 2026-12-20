"""Inside a gateway image, under Wine's Windows Python: imports, locks, clock rule, routes and the live tick stream with a SIMULATED terminal.

Run with the repository's ``tests`` folder beside it and no network. On an x86-64 host only: the x86 emulator of an Apple workstation stops
Wine (exit 133) as soon as uvicorn and websockets talk to each other, also without any code of this repository.
"""
# ruff: noqa
import asyncio, json, os, sys, urllib.parse
from datetime import UTC, datetime, timedelta

sys.path.insert(0, "/opt/acceptance")
import MetaTrader5  # noqa: F401  the real package loads; no terminal is started
import numpy as np
import uvicorn  # noqa: F401
from maq_brokers.mt5 import Mt5Broker
from maq_core import safety
from maq_core.clock import ManualClock
from maq_mt5_gateway import app as module
from maq_mt5_gateway.cli import calibrate_clock
from maq_mt5_gateway.clock import ServerClock
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

assert (safety.BROKER_WRITES_LOCKED, safety.MANUAL_DEMO_WRITES_ENABLED, safety.AUTO_DEMO_WRITES_ENABLED) == (True, False, False)
TOKEN, NOW = "synthetic-acceptance-token-0123456789", datetime(2027, 3, 17, 12, tzinfo=UTC)
sim = SimulatedTerminal(now=NOW)
sim.add_symbol("XAUUSD", bid=1000.0, ask=1000.2, digits=2, point=0.01)
sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 87654361, "server": "ICMarketsSC-Demo"}
wall = lambda text: int(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp())
sim.rates["XAUUSD"] = np.array([(wall(t), 1000.0 + n, 1001.0 + n, 999.0 + n, 1000.5 + n, 100, 20, 0) for n, t in enumerate(
    ("2027-03-12T17:00:00", "2027-03-16T18:00:00"))], dtype=[("time", "<i8"), ("open", "<f8"), ("high", "<f8"), ("low", "<f8"), ("close", "<f8"),
    ("tick_volume", "<u8"), ("spread", "<i4"), ("real_volume", "<u8")])


async def get(app, path, token=TOKEN, **query):
    """One request straight into the ASGI application."""
    sent, query = [], urllib.parse.urlencode(query).encode()
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
             "query_string": query, "root_path": "", "headers": [(b"host", b"gw"), (b"authorization", f"Bearer {token}".encode())], "client": ("127.0.0.1", 1), "server": ("gw", 80)}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return next(m["status"] for m in sent if m["type"] == "http.response.start"), json.loads(body or b"{}")


async def main():
    broker, clock = Mt5Broker(sim, clock=ManualClock(NOW), server_time_offset=timedelta(hours=3)), ServerClock(3.0, utc_clock=ManualClock(NOW))
    await broker.connect()
    await calibrate_clock(broker, clock, trigger="startup", auto=True, server="ICMarketsSC-Demo", now=NOW)
    app = module.create_app(broker, token=TOKEN, server_clock=clock)
    before = {"timeframe": "H1", "before": "2027-03-20T00:00:00Z"}
    code, body = await get(app, "/bars/XAUUSD/before", **before, count="10")
    assert code == 200 and body["server"] == "ICMarketsSC-Demo" and body["clock_rule"] == "gmt2_gmt3_us_dst", (code, body)
    assert [b["time"][:16] for b in body["bars"]] == ["2027-03-12T15:00", "2027-03-16T15:00"], body["bars"]  # both sides of the US change
    assert (await get(app, "/bars/XAUUSD/before", token="wrong", **before))[0] == 401
    assert (await get(app, "/bars/XAUUSD/before", timeframe="H1", before="0001-01-01T00:00:00Z"))[0] == 422
    code, tick = await get(app, "/ticks/XAUUSD")
    assert code == 200 and tick["bid"] == 1000.0
    code, deals = await get(app, "/deals", since="2027-03-01T00:00:00Z")
    assert code == 200, (code, deals)
    code, status = await get(app, "/status")
    assert code == 200 and "87654361" not in json.dumps(status)


async def stream():
    """The live ticks over a real socket, server and client both inside this Windows Python: order, equal ticks, resuming, refusals."""
    import socket
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus
    from maq_brokers.tick_stream import TickStreamClient, following
    now = datetime.now(UTC); live = SimulatedTerminal(now=now); live.add_symbol("XAUUSD", bid=1000.0, ask=1000.1, digits=2, point=0.01)
    live.account = {**live.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 87654870, "server": "ICMarketsSC-Demo"}
    dtype = [("time", "<i8"), ("bid", "<f8"), ("ask", "<f8"), ("last", "<f8"), ("volume", "<u8"), ("time_msc", "<i8"), ("flags", "<u4"), ("volume_real", "<f8")]
    start = int(live.symbol_info_tick("XAUUSD").time) * 1000; rows = [(start // 1000, 1000.0, 1000.1, 0.0, 0, start, 6, 0.0)]
    live.ticks["XAUUSD"] = np.array(rows, dtype=dtype)
    broker = Mt5Broker(live, server_time_offset=timedelta(0)); await broker.connect(); app = module.create_app(broker, tick_symbol="XAUUSD", token=TOKEN)
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", ws="websockets-sansio", ws_max_size=1024, ws_per_message_deflate=False))
    task = asyncio.create_task(server.serve())
    while not server.started: await asyncio.sleep(0.02)
    class Sink:
        seen, drops, losses, beats = [], [], [], []
        def hello(self, h): pass
        def ticks(self, t): self.seen.extend(t)
        def heartbeat(self, f): self.beats.append(f)
        def lost(self, r): self.losses.append(r)
        def disconnected(self, r): self.drops.append(r)
    sink, opened = Sink(), []
    def track(*a, **k): opened.append(connect(*a, **k)); return opened[-1]
    client = TickStreamClient(f"http://127.0.0.1:{port}", TOKEN, "XAUUSD", sink, connect=track)
    async def until(f, seconds=60):
        async with asyncio.timeout(seconds):
            while not f(): await asyncio.sleep(0.02)
    async with following(client):
        await until(lambda: sink.seen)
        for n in range(1, 121):
            ms = start + (n // 2) * 40; rows.append((ms // 1000, 1000.0 + n, 1000.1 + n, 0.0, 0, ms, 6, 0.0)); live.ticks["XAUUSD"] = np.array(rows, dtype=dtype)
            if n in (40, 80): opened[-1].connection.transport.abort()
            await asyncio.sleep(0.03)
        await until(lambda: len(sink.seen) == 121); await until(lambda: sink.beats)
    assert [t.seq for t in sink.seen] == list(range(1, 122)) and [t.bid for t in sink.seen] == [1000.0 + n for n in range(121)], sink.seen[-3:]
    assert sink.losses == [] and len(sink.drops) == 2 and sink.beats[-1]["state"] == "live", (sink.losses, sink.drops)
    try:
        async with connect(f"ws://127.0.0.1:{port}/ticks/XAUUSD/stream", additional_headers={"Authorization": "Bearer wrong"}, proxy=None): raise SystemExit("an unknown token was accepted")
    except InvalidStatus as refused: assert refused.response.status_code == 403
    server.should_exit = True; await task; await broker.close()
    return sink.beats[-1]


asyncio.run(main())
facts = asyncio.run(stream())
print("PASS live ticks under Wine: 121 ticks in order across two cut connections, a wrong token refused; reading interval ms", facts["interval_ms"], "read ms", facts["read_ms"])
print("PASS candidate gateway under Wine: imports, locks, times across the clock change, /before, /deals, /ticks, masked status")
sys.stdout.flush()
os._exit(0)
